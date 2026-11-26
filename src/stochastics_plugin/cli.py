"""The ``stochastics-plugin`` command.

``stochastics-plugin`` (or ``stochastics-plugin run``) is the container's entry point: the cloud-compute SDK's
``PluginManager`` reads the payload named by ``CC_PAYLOAD_ID`` from the ``CC`` store and connects the payload's
stores, then every action runs in order through ``stochastics_plugin.runtime.run_action``. Every action is
validated before the first one runs, so a malformed payload fails before any work (exit code 2).

Other subcommands serve development and the container smoke test:

- ``run-local --payload FILE --store-root DIR``: the same run with a payload file and every data store mapped to
  ``DIR/<store name>`` (no S3, no ``CC_*`` credentials).
- ``validate FILE...``: validate payload files against the action schemas, without data.
- ``schema ACTION``: print an action's JSON Schema.
- ``--self-check``: print the plugin, Stochastics and Numerics identities, start .NET and load Numerics (printing
  the loaded ``Numerics.dll`` SHA-256), import every engine module the actions call, and validate every sample
  payload.

The process exits with the code of the cloud-compute registry (``stochastics_plugin.exit_codes``); a failure
logs one terminal error record naming the failure class, the data source and the exit code (STD-PLG-024).
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import logging
import signal
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from stochastics_plugin import __version__
from stochastics_plugin.errors import ConfigurationError, TerminationRequested
from stochastics_plugin.exit_codes import ExitCode, classify
from stochastics_plugin.logging_setup import LOG_CONTEXT, configure
from stochastics_plugin.registry import ACTIONS, action_name
from stochastics_plugin.runtime import ActionOutcome, run_action, validate_action
from stochastics_plugin.storage import DataSourceResolver, local_store_factory, sdk_store_factory

__all__ = ["load_payload_file", "main", "run_payload", "sdk_payload", "validate_payload"]

log = logging.getLogger("stochastics_plugin.cli")


def load_payload_file(path: Path) -> Any:
    """Read a payload file into the SDK's ``Payload`` with the SDK's own template substitution.

    The substitution (``{ATTR::name}``, ``{ENV::NAME}``) is the SDK's ``PluginManager`` code, run on a manager
    built without its store connection, so a local run resolves paths exactly as a cloud run does.

    Parameters
    ----------
    path : pathlib.Path
        The payload JSON file.

    Returns
    -------
    cc.plugin_manager.Payload
        The payload with its templates substituted.
    """
    from cc.plugin_manager import Iomgr, Payload, PluginManager

    try:
        # The SDK prints a line per data store it builds; keep standard output for the plugin's own lines.
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            payload = Payload.from_json(Path(path).read_text(encoding="utf-8"))
        for line in printed.getvalue().splitlines():
            log.debug("cc-py-sdk: %s", line)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ConfigurationError(f"The payload file {path} cannot be read: {type(error).__name__}: {error}") from error
    manager = object.__new__(PluginManager)
    manager.payload = payload
    manager._iomgr = Iomgr(payload.attributes, payload.stores, payload.inputs, payload.outputs)
    try:
        manager._substituteAttributeTemplates()
        manager._substituteStoreTemplates()
        manager._substituteInputTemplates()
        manager._substituteOutputTemplates()
        manager._substituteActionTemplates()
    except (KeyError, AttributeError, TypeError, IndexError, ValueError) as error:
        # cc-py-sdk 05aa719 raises AttributeError for a {ENV::NAME} template whose variable is unset.
        raise ConfigurationError(f"Payload template substitution failed: {type(error).__name__}: {error}") from error
    return payload


def _actions(payload: Any) -> list[tuple[Any, str]]:
    actions = payload.actions if isinstance(payload.actions, list) else []
    if not actions:
        raise ConfigurationError("The payload declares no action.")
    resolved = []
    for position, action in enumerate(actions):
        name = action_name(action)
        if name is None:
            raise ConfigurationError(f"Action {position} ({getattr(action, 'type', None)!r} / "
                                     f"{getattr(action, 'name', None)!r}) is not one of {sorted(ACTIONS)}.")
        resolved.append((action, name))
    return resolved


def validate_payload(payload: Any) -> list[str]:
    """Validate every action of a payload against its schema (no store is touched).

    Parameters
    ----------
    payload : cc.plugin_manager.Payload
        The payload.

    Returns
    -------
    list of str
        The action names, in payload order.
    """
    names = []
    for action, name in _actions(payload):
        resolver = DataSourceResolver(payload, action, lambda store: None)
        validate_action(ACTIONS[name], payload, action, resolver)
        names.append(name)
    return names


def run_payload(payload: Any, store_factory: Callable[[Any], Any], *, work_root: Path | None = None,
                environment: dict[str, str] | None = None, keep_work_directory: bool = False) -> list[ActionOutcome]:
    """Validate every action, then run them in order.

    Parameters
    ----------
    payload : cc.plugin_manager.Payload
        The payload.
    store_factory : callable
        Builds an ``ObjectStore`` from an SDK ``DataStore``.
    work_root : pathlib.Path, optional
        The parent of the actions' work directories (``default_work_root`` when omitted).
    environment : dict, optional
        The environment the actions read (the process environment when omitted).
    keep_work_directory : bool, optional
        Whether a successful action's work directory is kept.

    Returns
    -------
    list of ActionOutcome
        One outcome per action, in payload order.
    """
    validate_payload(payload)
    outcomes = []
    for action, name in _actions(payload):
        resolver = DataSourceResolver(payload, action, store_factory)
        outcomes.append(run_action(ACTIONS[name], payload, action, resolver, work_root=work_root,
                                   environment=environment, keep_work_directory=keep_work_directory))
    return outcomes


def _terminate(signum: int, frame: Any) -> None:
    raise TerminationRequested(f"Received signal {signum}; stopping (the job may be retried).")


def _install_signal_handlers() -> None:
    for name in ("SIGTERM", "SIGINT"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _terminate)


def sdk_payload() -> Any:
    """Load the payload of ``CC_PAYLOAD_ID`` through the SDK's ``PluginManager``, its stores connected.

    The manager reads the payload from the ``CC`` store below ``CC_ROOT``, substitutes its templates and connects
    every store it declares with that store's profile credentials (``<PROFILE>_AWS_*``); nothing is written.

    Returns
    -------
    cc.plugin_manager.Payload
        The payload, each S3 store connected.

    Raises
    ------
    ConfigurationError
        For a missing ``CC_*`` or store profile variable (credentials, bucket, region), or a payload whose templates
        do not substitute (exit 2).
    """
    from cc.plugin_manager import PluginManager

    try:
        manager = PluginManager()
    except KeyError as error:  # a CC_* or <PROFILE>_AWS_* variable, or a template naming an absent attribute
        raise ConfigurationError(f"The payload cannot be loaded: missing {error}.") from error
    except (AttributeError, TypeError, IndexError, ValueError) as error:
        # cc-py-sdk 05aa719 raises AttributeError for a {ENV::NAME} template whose variable is unset.
        raise ConfigurationError(f"The payload cannot be loaded: {type(error).__name__}: {error}") from error
    return manager.get_payload()


def _run_sdk(arguments: argparse.Namespace) -> int:
    run_payload(sdk_payload(), sdk_store_factory, work_root=arguments.work_directory,
                keep_work_directory=arguments.keep_work_directory)
    return ExitCode.SUCCESS


def _run_local(arguments: argparse.Namespace) -> int:
    payload = load_payload_file(arguments.payload)
    outcomes = run_payload(payload, local_store_factory(arguments.store_root), work_root=arguments.work_directory,
                           keep_work_directory=arguments.keep_work_directory)
    for outcome in outcomes:
        log.info("%s: %s (run key %s)", outcome.action, outcome.status, outcome.run_key)
    return ExitCode.SUCCESS


def _validate(arguments: argparse.Namespace) -> int:
    for path in arguments.payloads:
        names = validate_payload(load_payload_file(path))
        print(f"{path}: valid ({', '.join(names)})")
    return ExitCode.SUCCESS


def _schema(arguments: argparse.Namespace) -> int:
    from stochastics_plugin.validation import load_schema

    print(json.dumps(load_schema(arguments.action), indent=2))
    return ExitCode.SUCCESS


def _index_bundle(arguments: argparse.Namespace) -> int:
    from stochastics_plugin.bundle import write_bundle_index

    path = write_bundle_index(arguments.folder, arguments.output)
    log.info("wrote the bundle index %s", path)
    return ExitCode.SUCCESS


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stochastics-plugin",
                                     description="The cloud-compute plugin around the Stochastics package.")
    parser.add_argument("--version", action="version", version=f"stochastics-plugin {__version__}")
    parser.add_argument("--self-check", action="store_true",
                        help="print the identities, load Numerics, import the engine and validate the sample payloads")
    parser.add_argument("--payloads", type=Path, help="the sample payload directory the self-check validates")
    commands = parser.add_subparsers(dest="command")
    run = commands.add_parser("run", help="run the payload of CC_PAYLOAD_ID through the cloud-compute SDK")
    local = commands.add_parser("run-local", help="run a payload file against local directories")
    local.add_argument("--payload", required=True, type=Path, help="the payload file")
    local.add_argument("--store-root", required=True, type=Path, help="the directory holding one folder per store")
    for command in (run, local):
        command.add_argument("--work-directory", type=Path, help="the root of the action work directories")
        command.add_argument("--keep-work-directory", action="store_true", help="keep work directories on success")
    validate = commands.add_parser("validate", help="validate payload files against the action schemas")
    validate.add_argument("payloads", nargs="+", type=Path)
    schema = commands.add_parser("schema", help="print an action's JSON Schema")
    schema.add_argument("action", choices=sorted(ACTIONS))
    bundle = commands.add_parser("index-bundle", help="write the directory index of a study arm's bundle files, so a "
                                 "store can serve the folder as a study_bundle input")
    bundle.add_argument("folder", type=Path, help="the study arm's folder")
    bundle.add_argument("--output", type=Path, help="where to write the index (default <folder>/.files.json)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return the process exit code.

    Parameters
    ----------
    argv : sequence of str, optional
        The arguments; ``sys.argv[1:]`` by default.

    Returns
    -------
    int
        The exit code of the cloud-compute registry.
    """
    parser = _parser()
    try:
        arguments = parser.parse_args(argv)
    except SystemExit as error:  # --help and --version exit 0; invalid arguments are a usage error
        return ExitCode.SUCCESS if not error.code else ExitCode.CONFIGURATION
    configure()
    _install_signal_handlers()
    try:
        if arguments.self_check:
            from stochastics_plugin.self_check import run_self_check
            return run_self_check(arguments.payloads)
        handlers = {None: _run_sdk, "run": _run_sdk, "run-local": _run_local, "validate": _validate,
                    "schema": _schema, "index-bundle": _index_bundle}
        if arguments.command is None:
            arguments.work_directory, arguments.keep_work_directory = None, False
        return handlers[arguments.command](arguments)
    except Exception as error:  # every failure ends with one terminal record and a registered exit code
        return _fail(error)
    except KeyboardInterrupt as error:
        return _fail(error)


def _fail(error: BaseException) -> int:
    result = classify(error)
    data_source = getattr(error, "data_source", None) or "-"
    log.error("terminal failure: class=%s exit_code=%d retryable=%s data_source=%s rule=%s error=%s: %s",
              result.failure_class.replace(" ", "-"), int(result.code), result.retryable, data_source, result.reason,
              type(error).__name__, error, exc_info=result.code == ExitCode.INTERNAL)
    LOG_CONTEXT.pop("run", None)
    return int(result.code)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
