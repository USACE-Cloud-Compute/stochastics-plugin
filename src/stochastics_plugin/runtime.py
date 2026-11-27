"""Run one action: validate, fetch inputs, skip or resume, compute, commit outputs, write the marker.

``run_action`` is the single path every action takes, whether the cloud-compute SDK loop or ``run-local``
invoked it:

1. The action's attributes (the payload's attributes fill any the action omits) are parsed and validated with
   its data sources against its schema; a violation is a ``ConfigurationError`` (exit code 2).
2. Every declared input is fetched into the action's work directory and hashed; a declared input that is absent,
   or a directory input whose index is malformed or whose files differ from it, is an ``InputError`` (exit code 3),
   whether the schema requires the input or leaves it optional (an optional input is optional to declare). An
   input of kind ``file-per-event`` or ``directory-per-event`` is a key template naming ``{event_number}``: it is
   fetched once for every event number of the run (``first_event_number`` to ``first_event_number + R x E - 1``
   from the attributes ``first_event_number``, ``realization_count`` and ``events_per_realization``) into
   ``<local>/<event number>``, an event whose object does not exist is left out, and the input's identity is the
   SHA-256 of every event's digest (``per_event_identity``). An input of kind ``recipe-tables`` is a recipe
   directory fetched without its event chunks (the manifest and the side tables an event job reads beside its
   slice); one of kind ``slices`` is a slices directory of which only ``index.json`` is fetched, each slice file
   being fetched on demand (``ActionContext.fetch_deferred``) and checked against the directory index, whose
   SHA-256 is the input's identity either way.
3. The run key is computed (``stochastics_plugin.checkpoint``). A marker of the same run key with every declared
   output and verified object size and SHA-256 means the action is skipped. Local outputs already staged complete
   for the same run key (an earlier attempt that failed while publishing) are published without recomputing.
4. The action computes into its staging directory, inside ``refusals`` and ``reading_input`` blocks that turn
   engine refusals into configuration errors and unreadable inputs into input errors.
5. The outputs are committed through temporary keys and the marker is written last.

The work directory of a successful run is removed; a failed run keeps it for diagnosis (STD-PLG-004).
"""

from __future__ import annotations

import contextlib
import dis
import json
import logging
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from pynumerics.identity import file_sha256
from stochastics.identity import sha256_hex

from stochastics_plugin import checkpoint
from stochastics_plugin.bundle import is_bundle_file
from stochastics_plugin.errors import ConfigurationError, InputError, NumericalError, PluginError
from stochastics_plugin.exit_codes import ExitCode, classify
from stochastics_plugin.logging_setup import LOG_CONTEXT
from stochastics_plugin.storage import DataSourceResolver, ObjectStore, join_key
from stochastics_plugin.validation import action_document, coerce_attributes, load_schema, validate_document
from stochastics_plugin.versions import engine_identity
from stochastics_plugin.worker_sizing import WorkerSizing, compute_threads, limit_numba_threads, resolve_workers

__all__ = ["EVENT_NUMBER", "PARTIAL_DIRECTORY_KINDS", "PER_EVENT_KINDS", "ActionContext", "ActionOutcome",
           "ActionSpec", "default_work_root", "per_event_identity", "reading_input", "refusals", "run_action",
           "peak_memory_bytes", "run_event_numbers", "validate_action"]

log = logging.getLogger("stochastics_plugin.runtime")

_STAGED_COMPLETE = ".staged-complete"


def peak_memory_bytes() -> int | None:
    """Return the process's peak resident memory so far in bytes, or None where the platform does not report it.

    Linux (the image) reports the peak resident set size through ``getrusage`` (``ru_maxrss``, in KiB; macOS in
    bytes); Windows reports the peak working set through ``psutil`` when it is installed. The figure is the
    process's peak since it started, so in a process that runs several actions it covers the earlier ones too.

    Returns
    -------
    int or None
        The peak in bytes.
    """
    try:
        import resource
    except ImportError:
        try:
            import psutil
        except ImportError:
            return None
        peak = getattr(psutil.Process().memory_info(), "peak_wset", None)
        return int(peak) if peak else None
    peak = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    return peak if sys.platform == "darwin" else peak * 1024  # macOS reports bytes, Linux KiB


def _staged_complete(root: Path, key: str) -> bool:
    """Trust resumable staging only while its recorded file identities still match."""
    try:
        record = json.loads((root / _STAGED_COMPLETE).read_bytes())
        return record == {"run_key": key, "index": checkpoint.directory_index(root / "staged")}
    except (OSError, ValueError, TypeError):
        return False

PER_EVENT_KINDS = ("file-per-event", "directory-per-event")
"""Input kinds fetched once per event number of the run from a key template naming ``{event_number}``."""

PARTIAL_DIRECTORY_KINDS = ("recipe-tables", "slices", "study-bundle")
"""Directory input kinds fetched in part: a recipe without its event chunks, a slices directory's index alone (its
slice files on demand), and a study arm's folder without its working files (its bundle,
``stochastics_plugin.bundle``)."""

EVENT_NUMBER = "{event_number}"
"""The placeholder of a per-event key template."""


def run_event_numbers(attributes: Mapping[str, Any]) -> list[int]:
    """Return every event number of a run from its attributes.

    Parameters
    ----------
    attributes : mapping
        The validated attributes: ``first_event_number``, ``realization_count`` and ``events_per_realization``.

    Returns
    -------
    list of int
        ``first_event_number`` to ``first_event_number + realization_count x events_per_realization - 1``.

    Raises
    ------
    ConfigurationError
        If an attribute is missing or a count is not positive.
    """
    try:
        first = int(attributes["first_event_number"])
        realizations = int(attributes["realization_count"])
        events = int(attributes["events_per_realization"])
    except KeyError as error:
        raise ConfigurationError(f"A per-event input needs the attribute {error.args[0]}.") from None
    if realizations < 1 or events < 1:
        raise ConfigurationError("realization_count and events_per_realization must be positive.")
    return list(range(first, first + realizations * events))


def per_event_identity(digests: Mapping[int, str]) -> str:
    """Return the identity of a per-event input: the SHA-256 of ``<event number>=<digest>`` lines in event order.

    Parameters
    ----------
    digests : mapping
        Event number to the SHA-256 of its object (``"absent"`` for a missing one).

    Returns
    -------
    str
        The hexadecimal SHA-256.
    """
    text = "\n".join(f"{number}={digests[number]}" for number in sorted(digests))
    return sha256_hex(text.encode("ascii"))


def _fetch_per_event(store: ObjectStore, template: str, kind: str, local: Path, name: str,
                     numbers: list[int]) -> tuple[str, int]:
    """Fetch one object per event number from a key template; return the identity and the count fetched."""
    if EVENT_NUMBER not in template:
        raise ConfigurationError(f"The per-event input {name!r} must name {EVENT_NUMBER} in its path; got "
                                 f"{template!r}.", data_source=name)
    digests: dict[int, str] = {}
    fetched = 0
    for number in numbers:
        key = template.replace(EVENT_NUMBER, str(number))
        target = local / str(number)
        if kind == "directory-per-event":
            if store.read_bytes(join_key(key, checkpoint.DIRECTORY_INDEX)) is None:
                digests[number] = "absent"
                continue
            digests[number] = checkpoint.fetch_directory(store, key, target, name)
        else:
            if not store.exists(key):
                digests[number] = "absent"
                continue
            path = target / _basename(key)
            store.download(key, path)
            digests[number] = file_sha256(path)
        fetched += 1
    local.mkdir(parents=True, exist_ok=True)
    return per_event_identity(digests), fetched


@dataclass(frozen=True)
class ActionSpec:
    """An action of the registry.

    Parameters
    ----------
    name : str
        The action name, as payloads write it.
    summary : str
        One line describing the action.
    run : callable
        ``run(context)``: computes the outputs into the staging paths.
    precheck : callable, optional
        ``precheck(attributes)``: refuses a request the engine cannot serve (a stub) from the validated attributes
        alone, so the payload fails before any input is fetched or any action runs.
    precheck_document : callable, optional
        ``precheck_document(document)``: the same kind of refusal from the whole validated document
        (``{"attributes", "inputs", "outputs"}``), for a rule that depends on which inputs the action declares.
    """

    name: str
    summary: str
    run: Callable[[ActionContext], None]
    precheck: Callable[[dict[str, Any]], None] | None = None
    precheck_document: Callable[[dict[str, Any]], None] | None = None


@dataclass
class ActionContext:
    """What an action computes from and where it writes.

    Parameters
    ----------
    action : str
        The action name.
    attributes : dict
        The validated attributes, defaults included.
    environment : mapping
        The process environment.
    work_directory : pathlib.Path
        The action's private scratch directory.
    inputs : dict
        Data source name to path key to the local copy of the input (a file or a directory).
    outputs : dict
        Data source name to path key to the local staging path (a file to write, or a directory to fill).
    output_keys : dict
        Data source name to path key to the final store key (for provenance written into outputs).
    workers : WorkerSizing
        The worker count the container affords.
    summary : dict
        Fields the action reports; logged and returned with the outcome.
    deferred : dict
        Data source name to path key to ``(store, prefix, entries)``: a directory input whose files are fetched on
        demand (``fetch_deferred``), with the entries of its directory index.
    """

    action: str
    attributes: dict[str, Any]
    environment: Mapping[str, str]
    work_directory: Path
    inputs: dict[str, dict[str, Path]]
    outputs: dict[str, dict[str, Path]]
    output_keys: dict[str, dict[str, str]]
    workers: WorkerSizing
    summary: dict[str, Any] = field(default_factory=dict)
    deferred: dict[str, dict[str, tuple[ObjectStore, str, dict[str, dict[str, Any]]]]] = field(default_factory=dict)

    def fetch_deferred(self, name: str, path_key: str, relative: str) -> Path:
        """Fetch one file of a partly fetched directory input, checked against its directory index.

        Parameters
        ----------
        name : str
            The data source name.
        path_key : str
            The path key.
        relative : str
            The file's path below the directory (for example ``slice-00003.parquet``).

        Returns
        -------
        pathlib.Path
            The local file, below the input's local directory.

        Raises
        ------
        ConfigurationError
            If the input was not declared as a partly fetched directory.
        InputError
            If the directory index lists no such file, or the file is absent or differs from its digest.
        """
        try:
            store, prefix, entries = self.deferred[name][path_key]
        except KeyError:
            raise ConfigurationError(f"The {self.action} action needs input {name!r} path {path_key!r}.",
                                     data_source=name) from None
        entry = entries.get(relative)
        if entry is None:
            raise InputError(f"Directory input {name}/{path_key} lists no file {relative!r}.", data_source=name)
        target = self.inputs[name][path_key]
        local = target.joinpath(*relative.split("/"))
        if local.is_file() and file_sha256(local) == entry["sha256"]:
            return local
        return checkpoint.fetch_directory_file(store, prefix, entry, target, name)

    def input(self, name: str, path_key: str = "default") -> Path:
        """Return the local copy of a required input.

        Parameters
        ----------
        name : str
            The data source name.
        path_key : str, optional
            The path key (``default`` when omitted).

        Returns
        -------
        pathlib.Path
            The local file or directory.

        Raises
        ------
        ConfigurationError
            If the payload declared no such input.
        """
        try:
            return self.inputs[name][path_key]
        except KeyError:
            raise ConfigurationError(f"The {self.action} action needs input {name!r} path {path_key!r}.",
                                     data_source=name) from None

    def optional_input(self, name: str, path_key: str = "default") -> Path | None:
        """Return the local copy of an optional input, or None when it was not supplied.

        Parameters
        ----------
        name : str
            The data source name.
        path_key : str, optional
            The path key (``default`` when omitted).

        Returns
        -------
        pathlib.Path or None
            The local file or directory, or None.
        """
        return self.inputs.get(name, {}).get(path_key)

    def output(self, name: str, path_key: str = "default") -> Path:
        """Return the staging path of an output (create the file, or fill the directory).

        Parameters
        ----------
        name : str
            The data source name.
        path_key : str, optional
            The path key (``default`` when omitted).

        Returns
        -------
        pathlib.Path
            The staging path.

        Raises
        ------
        ConfigurationError
            If the payload declared no such output.
        """
        try:
            return self.outputs[name][path_key]
        except KeyError:
            raise ConfigurationError(f"The {self.action} action needs output {name!r} path {path_key!r}.",
                                     data_source=name) from None

    def has_output(self, name: str, path_key: str = "default") -> bool:
        """Return whether the payload declared an output.

        Parameters
        ----------
        name : str
            The data source name.
        path_key : str, optional
            The path key (``default`` when omitted).

        Returns
        -------
        bool
            True when the output is declared.
        """
        return path_key in self.outputs.get(name, {})


@dataclass(frozen=True)
class ActionOutcome:
    """The result of one action run.

    Parameters
    ----------
    action : str
        The action name.
    status : str
        ``"computed"``, ``"skipped"`` (complete outputs found) or ``"republished"`` (staged outputs published).
    run_key : str
        The run key.
    marker : dict or None
        The marker written (None when skipped).
    summary : dict
        The action's reported fields.
    """

    action: str
    status: str
    run_key: str
    marker: dict[str, Any] | None
    summary: dict[str, Any]


def default_work_root() -> Path:
    """Return the default root of action work directories.

    Returns
    -------
    pathlib.Path
        ``<temporary directory>/stochastics-plugin``.
    """
    return Path(tempfile.gettempdir()) / "stochastics-plugin"


@contextlib.contextmanager
def refusals(what: str, *, parsing: bool = False) -> Iterator[None]:
    """Turn an engine refusal of the configuration (``ValueError``, ``TypeError``) into a configuration error.

    The engine validates its arguments at entry and raises ``ValueError`` or ``TypeError`` naming the offending
    argument (and ``RecipeValidationError`` / ``KnowledgeError``, both ``ValueError``, with a stable code); with a
    validated payload such a refusal means the configuration does not fit the inputs, exit code 2. A ``TypeError``
    is a refusal only when an explicit ``raise`` statement of Stochastics, pynumerics or the plugin raised it: the
    innermost traceback frame of those packages stopped on a ``RAISE_VARARGS`` instruction (decided from the
    bytecode, so it needs no source file). One the interpreter raises from an operation (an unsupported operand, a
    wrong call signature, a builtin conversion such as ``operator.index`` or ``float`` refusing its argument), or
    another library raises, is a defect and propagates unchanged (exit code 1).

    A block that only reads a payload object into an engine record (a ``from_dict`` of a free-form attribute, a
    conversion of an attribute value) passes ``parsing=True``: there every ``TypeError`` is the payload giving a
    value of the wrong type, a refusal of the configuration, whatever raised it. A failure that ``classify`` finds
    retryable (a network or resource failure) keeps its own class.

    Parameters
    ----------
    what : str
        What the engine was asked to accept, named in the error.
    parsing : bool, default False
        Whether the block only parses payload values, so that any ``TypeError`` in it is a refusal.

    Yields
    ------
    None
        Control to the block that calls the engine.

    Raises
    ------
    ConfigurationError
        For a ``ValueError``, or a ``TypeError`` an explicit ``raise`` of the engine raised, in the block (exit 2)
        that ``classify`` does not find retryable.
    NumericalError
        For the engine's ``UnrepresentableQuantileError`` (a ``ValueError``; exit 6).
    """
    try:
        yield
    except PluginError:
        raise
    except (ValueError, TypeError) as error:
        _keep_retryable_or_numerical(error, what)
        if isinstance(error, TypeError) and not parsing and not _raised_as_refusal(error):
            raise
        raise ConfigurationError(f"The engine refused {what}: {type(error).__name__}: {error}") from error


def _keep_retryable_or_numerical(error: BaseException, what: str) -> None:
    """Re-raise a retryable failure unchanged, and an engine numerical failure as a ``NumericalError`` (exit 6).

    The engine's ``UnrepresentableQuantileError`` is a ``ValueError``: a curve whose quantile at a sampled probability
    is not finite and nonnegative is a numerical failure, not a refusal of the configuration or an unreadable input.
    """
    decided = classify(error)
    if decided.retryable:
        raise error
    if decided.code is ExitCode.NUMERICAL:
        raise NumericalError(f"The engine could not represent a value in {what}: {error}") from error


_REFUSING_PACKAGES = frozenset({"stochastics", "stochastics_plugin", "pynumerics"})
"""The packages whose explicit ``raise TypeError`` statements validate arguments (a refusal of the request)."""


def _raised_as_refusal(error: BaseException) -> bool:
    """Whether a ``TypeError`` was raised by an explicit ``raise`` statement of the engine or the plugin.

    The engine refuses a wrong argument type with ``raise TypeError(...)`` naming the argument. The innermost
    traceback frame of Stochastics, pynumerics or the plugin is found and the instruction it stopped on
    (``tb_lasti``) read from its code object: only ``RAISE_VARARGS`` (``raise X``, ``raise X from Y``) is a refusal.
    A ``TypeError`` the interpreter raises from any other instruction (an operand, a call, a builtin conversion,
    even one evaluated inside a ``raise`` expression), or that leaves no frame of those packages, is a defect.
    """
    innermost = None
    traceback = error.__traceback__
    while traceback is not None:
        package = str(traceback.tb_frame.f_globals.get("__name__", "")).split(".", 1)[0]
        if package in _REFUSING_PACKAGES:
            innermost = traceback
        traceback = traceback.tb_next
    if innermost is None:
        return False
    for instruction in dis.get_instructions(innermost.tb_frame.f_code):
        if instruction.offset == innermost.tb_lasti:
            return instruction.opname == "RAISE_VARARGS"
    return False


@contextlib.contextmanager
def reading_input(name: str) -> Iterator[None]:
    """Turn a failure to read or validate an input (``OSError``, ``ValueError``, ``LookupError``) into an input error.

    ``LookupError`` covers the engine's lookups of what an input lacks (a day no AORC store holds, a store year
    absent from a chunk cache's snapshot) as well as ``KeyError``.

    A failure that ``classify`` finds retryable keeps its own class: a full disk (exit 5), a reset connection or a
    timeout (exit 4) say nothing about the input, and the platform may retry them.

    Parameters
    ----------
    name : str
        The input's data source name, reported in the error.

    Yields
    ------
    None
        Control to the block that reads the input.

    Raises
    ------
    InputError
        For an ``OSError``, ``ValueError``, ``LookupError`` or ``EOFError`` raised in the block (exit 3) that
        ``classify`` does not find retryable.
    NumericalError
        For the engine's ``UnrepresentableQuantileError`` (a ``ValueError``; exit 6).
    """
    try:
        yield
    except PluginError:
        raise
    except (OSError, ValueError, LookupError, EOFError) as error:
        _keep_retryable_or_numerical(error, f"input {name!r}")
        raise InputError(f"Input {name!r} cannot be read: {type(error).__name__}: {error}", data_source=name) from error


def _kinds(schema: Mapping[str, Any], section: str) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Return data source name to path key to kind (``file`` or ``directory``), and the required names."""
    block = schema.get("properties", {}).get(section, {})
    kinds: dict[str, dict[str, str]] = {}
    for name, source in block.get("properties", {}).items():
        kinds[name] = {key: prop.get("x-kind", "file") for key, prop in source.get("properties", {}).items()}
    return kinds, list(block.get("required", []))


def _open_kinds(schema: Mapping[str, Any], section: str) -> dict[str, str]:
    """Return data source name to the kind of every path key it takes beyond its listed ones.

    A data source whose schema gives ``additionalProperties`` a schema (with ``x-kind``) takes path keys the payload
    chooses, one per file (the ``fragility_curves`` input of ``sample-events``: one curve file per path key).
    """
    block = schema.get("properties", {}).get(section, {})
    return {name: source["additionalProperties"].get("x-kind", "file")
            for name, source in block.get("properties", {}).items()
            if isinstance(source.get("additionalProperties"), Mapping)}


def _merged_attributes(payload: Any, action: Any, schema: Mapping[str, Any]) -> dict[str, Any]:
    """Return the action's attributes, filled from the payload's attributes for any declared one it omits."""
    declared = schema.get("properties", {}).get("attributes", {}).get("properties", {})
    own = dict(getattr(action, "attributes", None) or {})
    shared = dict(getattr(payload, "attributes", None) or {})
    for name in declared:
        if name not in own and name in shared:
            own[name] = shared[name]
    return own


def _is_event_chunk(relative: str) -> bool:
    """Whether a recipe directory's file is one of its event chunks (``events-<chunk>.parquet``)."""
    name = PurePosixPath(relative).name
    return name.startswith("events-") and name.endswith(".parquet")


_PARTIAL_INCLUDE: dict[str, Callable[[str], bool]] = {
    "recipe-tables": lambda relative: not _is_event_chunk(relative),
    "slices": lambda relative: relative == "index.json",
    "study-bundle": is_bundle_file,
}
"""The files of a partly fetched directory input that are fetched before the action runs."""


def _basename(key: str) -> str:
    return PurePosixPath(key).name or "object"


def validate_action(spec: ActionSpec, payload: Any, action: Any, resolver: DataSourceResolver) -> dict[str, Any]:
    """Validate an action's attributes and data sources against its schema, without touching a store.

    Parameters
    ----------
    spec : ActionSpec
        The registered action.
    payload : cc.plugin_manager.Payload
        The payload, whose attributes fill any the action omits.
    action : cc.plugin_manager.Action
        The action being validated.
    resolver : DataSourceResolver
        The resolver of the action's data sources.

    Returns
    -------
    dict
        The validated action document (``attributes`` with defaults, ``inputs`` and ``outputs`` path maps).

    Raises
    ------
    ConfigurationError
        Listing every violation with its JSON pointer, or the stub of a request the engine cannot serve.
    """
    schema = load_schema(spec.name)
    input_kinds, _ = _kinds(schema, "inputs")
    output_kinds, _ = _kinds(schema, "outputs")
    # The payload's data sources are shared by its actions, so a name another action reads is not refused there;
    # a data source the action declares itself is meant for it, and an unknown name is a misspelling.
    for kind, known in (("inputs", input_kinds), ("outputs", output_kinds)):
        unknown = sorted({name for name in resolver.action_declared(kind) if name not in known})
        if unknown:
            raise ConfigurationError(f"The {spec.name} action declares {kind} {', '.join(unknown)}, which it does "
                                     f"not take (it takes {', '.join(sorted(known)) or 'none'}).",
                                     data_source=unknown[0])
    declared_inputs = {k: v for k, v in resolver.declared("inputs").items() if k in input_kinds}
    declared_outputs = {k: v for k, v in resolver.declared("outputs").items() if k in output_kinds}
    attributes = coerce_attributes(_merged_attributes(payload, action, schema), schema)
    document = validate_document(spec.name, action_document(attributes, declared_inputs, declared_outputs))
    if spec.precheck is not None:
        spec.precheck(document["attributes"])
    if spec.precheck_document is not None:
        spec.precheck_document(document)
    return document


def run_action(spec: ActionSpec, payload: Any, action: Any, resolver: DataSourceResolver, *,
               work_root: Path | None = None, environment: Mapping[str, str] | None = None,
               cgroup_root: Path | str = "/sys/fs/cgroup", keep_work_directory: bool = False) -> ActionOutcome:
    """Run one action of a payload end to end.

    Parameters
    ----------
    spec : ActionSpec
        The registered action.
    payload : cc.plugin_manager.Payload
        The payload (attributes and data sources shared by the actions).
    action : cc.plugin_manager.Action
        The action entry.
    resolver : DataSourceResolver
        Finds data sources and stores.
    work_root : pathlib.Path, optional
        The root of work directories (``default_work_root()`` by default).
    environment : mapping, optional
        The environment; the process environment by default.
    cgroup_root : pathlib.Path or str
        The cgroup mount point (worker sizing).
    keep_work_directory : bool, default False
        Keep the work directory after a successful run.

    Returns
    -------
    ActionOutcome
        What happened.
    """
    env = dict(os.environ if environment is None else environment)
    started = time.monotonic()
    LOG_CONTEXT["action"] = spec.name
    LOG_CONTEXT.pop("run", None)
    schema = load_schema(spec.name)
    input_kinds, required_inputs = _kinds(schema, "inputs")
    output_kinds, _ = _kinds(schema, "outputs")
    document = validate_action(spec, payload, action, resolver)
    declared_inputs, declared_outputs = document["inputs"], document["outputs"]
    for name, kind in _open_kinds(schema, "inputs").items():
        for path_key in declared_inputs.get(name, {}):
            input_kinds[name].setdefault(path_key, kind)
    attributes = document["attributes"]
    workers = resolve_workers(attributes, env, cgroup_root)
    threads = limit_numba_threads(compute_threads(workers.limits), env)
    log.info("validated %s: %d inputs, %d outputs, %d workers (%s), %s compute threads", spec.name,
             len(declared_inputs), len(declared_outputs), workers.workers, workers.source,
             "NUMBA_NUM_THREADS" if threads is None else threads)

    # Output keys first: they are part of the run identity.
    output_keys: dict[str, dict[str, str]] = {}
    stores: dict[str, ObjectStore] = {}
    commit_order: list[tuple[str, str, str, ObjectStore]] = []
    for name in output_kinds:
        if name not in declared_outputs:
            continue
        source = resolver.resolve("outputs", name)
        stores[source.store.name] = source.store
        for path_key in output_kinds[name]:
            if path_key in declared_outputs[name]:
                key = source.key(path_key)
                output_keys.setdefault(name, {})[path_key] = key
                commit_order.append((name, path_key, key, source.store))
    if not commit_order:
        raise ConfigurationError(f"The {spec.name} action declares no output.")
    destinations = [(store.name, out_key) for _, _, out_key, store in commit_order]
    if len(set(destinations)) != len(destinations):
        raise ConfigurationError(f"The {spec.name} action declares duplicate output destinations.")

    root = Path(work_root) if work_root is not None else default_work_root()
    attempt = root / f"{spec.name}-{os.getpid()}-{time.time_ns()}"
    inputs_dir = attempt / "inputs"
    local_inputs: dict[str, dict[str, Path]] = {}
    deferred: dict[str, dict[str, tuple[ObjectStore, str, dict[str, dict[str, Any]]]]] = {}
    input_identity: dict[str, str] = {}
    for name, keys in input_kinds.items():
        if name not in declared_inputs:
            continue
        source = resolver.resolve("inputs", name)
        stores.setdefault(source.store.name, source.store)
        for path_key, kind in keys.items():
            if path_key not in declared_inputs[name]:
                continue
            key = source.key(path_key)
            if kind in PER_EVENT_KINDS:
                target = inputs_dir / name / path_key
                digest, fetched = _fetch_per_event(source.store, key, kind, target, name,
                                                   run_event_numbers(attributes))
                local_inputs.setdefault(name, {})[path_key] = target
                input_identity[f"{name}/{path_key}"] = digest
                log.info("fetched per-event input %s/%s (%d events, identity %s)", name, path_key, fetched, digest)
                continue
            try:
                if kind in PARTIAL_DIRECTORY_KINDS:
                    target = inputs_dir / name / path_key
                    digest = checkpoint.fetch_directory(source.store, key, target, name,
                                                        include=_PARTIAL_INCLUDE[kind])
                    entries, _ = checkpoint.directory_entries(source.store, key, name)
                    deferred.setdefault(name, {})[path_key] = (source.store, key,
                                                               {str(e["path"]): e for e in entries})
                elif kind == "directory":
                    target = inputs_dir / name / path_key
                    digest = checkpoint.fetch_directory(source.store, key, target, name)
                else:
                    target = inputs_dir / name / path_key / _basename(key)
                    source.store.download(key, target)
                    digest = file_sha256(target)
            except InputError as error:
                # A declared input must exist and read: an input the schema leaves optional is optional to declare,
                # not to supply, so an absent object is never skipped (a conditionally required input, a replayed
                # plan or a job-status record would otherwise vanish silently), and a corrupt one is never "absent".
                status = "required" if name in required_inputs else "declared"
                raise InputError(f"The {status} input {name}/{path_key} ({key}) cannot be fetched: {error}",
                                 data_source=name) from error
            local_inputs.setdefault(name, {})[path_key] = target
            input_identity[f"{name}/{path_key}"] = digest
            log.info("fetched input %s/%s (%s, sha256 %s)", name, path_key, kind, digest)

    identity = {"action": spec.name, "attributes": checkpoint.identity_attributes(attributes), "inputs": input_identity,
                "outputs": {f"{n}/{k}": key for n, keys in output_keys.items() for k, key in keys.items()},
                "output_stores": {f"{n}/{k}": store.name for n, k, _, store in commit_order},
                "engine": engine_identity()}
    key = checkpoint.run_key(identity)
    LOG_CONTEXT["run"] = key[:12]
    primary_store = commit_order[0][3]
    marker = checkpoint.marker_key(commit_order[0][2])
    if checkpoint.is_complete(primary_store, marker, key, stores):
        log.info("outputs of run %s are complete (marker %s): skipping %s", key, marker, spec.name)
        shutil.rmtree(attempt, ignore_errors=True)
        return ActionOutcome(spec.name, "skipped", key, None, {})

    staged_root = root / f"{spec.name}-{key[:16]}"
    staged = staged_root / "staged"
    local_outputs: dict[str, dict[str, Path]] = {}
    for name, path_key, out_key, _ in commit_order:
        kind = output_kinds[name][path_key]
        local = staged / name / path_key
        local_outputs.setdefault(name, {})[path_key] = local if kind == "directory" else local / _basename(out_key)

    context = ActionContext(spec.name, attributes, env, attempt, local_inputs, local_outputs, output_keys, workers,
                            deferred=deferred)
    status = "computed"
    if _staged_complete(staged_root, key):
        status = "republished"
        log.info("outputs of run %s are staged complete in %s: publishing without recomputing", key, staged)
    else:
        shutil.rmtree(staged_root, ignore_errors=True)
        for name, keys in local_outputs.items():
            for path_key, local in keys.items():
                if output_kinds[name][path_key] == "directory":
                    local.mkdir(parents=True, exist_ok=True)
                else:
                    local.parent.mkdir(parents=True, exist_ok=True)
        attempt.mkdir(parents=True, exist_ok=True)
        spec.run(context)
        for name, path_key, _, _ in commit_order:
            local = local_outputs[name][path_key]
            empty = (not any(local.iterdir())) if local.is_dir() else not local.is_file()
            if empty:
                raise PluginError(f"The {spec.name} action wrote nothing to output {name}/{path_key}.",
                                  data_source=name)

    objects: list[checkpoint.CommitObject] = []
    for name, path_key, out_key, store in commit_order:
        local = local_outputs[name][path_key]
        if output_kinds[name][path_key] == "directory":
            index = checkpoint.directory_index(local)
            index_path = local / checkpoint.DIRECTORY_INDEX
            index_path.write_bytes(checkpoint.canonical_json(index))
            for entry in index["files"]:
                objects.append(checkpoint.CommitObject(store, join_key(out_key, entry["path"]),
                                                       local.joinpath(*entry["path"].split("/")), name))
            objects.append(checkpoint.CommitObject(store, join_key(out_key, checkpoint.DIRECTORY_INDEX),
                                                   index_path, name))
        else:
            objects.append(checkpoint.CommitObject(store, out_key, local, name))
    # Directory indices are part of the staged bytes too. Stamp only after every index is finalized.
    (staged_root / _STAGED_COMPLETE).write_bytes(checkpoint.canonical_json(
        {"run_key": key, "index": checkpoint.directory_index(staged)}))
    document_written = checkpoint.commit(objects, primary_store, marker, key, identity, spec.name)
    elapsed = time.monotonic() - started
    peak = peak_memory_bytes()
    written = sum(item.local.stat().st_size for item in objects)
    log.info("%s %s: %d objects committed (%d bytes), marker %s, %.1f s, peak memory %s", spec.name, status,
             len(objects), written, marker, elapsed, "unreported" if peak is None else f"{peak / 1e9:.2f} GB")
    if context.summary:
        log.info("%s summary: %s", spec.name, context.summary)
    if not keep_work_directory:
        shutil.rmtree(attempt, ignore_errors=True)
        shutil.rmtree(staged_root, ignore_errors=True)
    return ActionOutcome(spec.name, status, key, document_written, dict(context.summary))
