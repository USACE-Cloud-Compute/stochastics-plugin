"""``run-study``: run a storm-transposition study and publish its bundle.

Engine calls: ``stochastics.study.sst_run.load_study`` on the study file of the fetched ``study_folder`` (its paths
resolve relative to it, so they name the folder's files), ``stochastics.study.sst_run.run_study`` with the study's own
steps (``stochastics.study.sst_steps.STEPS``), and ``stochastics.recipe.study.read_study_bundle``, which checks the
bundle before it is published.

The ``study_bundle`` output is the study arm's bundle (Stochastics contracts Section 50), laid out where the bundle
reader looks, wherever the study file put each file:

- the tables of the study's ``out_dir/rainfall`` (``SstStudy.tables``) under ``out/rainfall``;
- the source catalog (``SstStudy.catalog``) and the normalized blob under ``catalog/``. The study step writes the blob
  beside the source catalog or in its overflow folder; the published ``normalized_catalog.json`` names the
  ``catalog/`` copy (its ``folder`` null);
- the geometry (``SstStudy.geometry``) as ``geometry.npz``;
- the data folder's other bundle files (``stochastics_plugin.bundle.is_bundle_file``: the normal grids, the elevation
  grid and the lapse estimates). Its working arrays and step stamps are left out.

``sample-events`` with ``transposition_generator: study-recipe`` reads the published folder as its ``study_bundle``
input. The optional ``run_record`` output holds the run's report page and receipts.

A gate that fails stops the runner (its later steps are not run, the report page still is); the action then refuses
the run with the gate, the step and each failing check. A step that deferred its work (a gate verdict that retries:
too little free disk for the normalized blob, a temperature that cannot be filled) is refused the same way, since the
bundle is unfinished. Either refusal publishes nothing.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from stochastics_plugin.bundle import is_bundle_file
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, ActionSpec, refusals
from stochastics_plugin.storage import posix_relative

__all__ = ["RUN_RECORD_FILES", "SPEC", "run"]

LOG = logging.getLogger(__name__)

RUN_RECORD_FILES = ("report.html", "run_receipt.json", "gates.json", "timings.csv", "run_inputs.json")
"""The out folder's files the ``run_record`` output holds, each when the run wrote it."""


def _steps() -> Any:
    """Return the steps to run: None, the study's own (``stochastics.study.sst_steps.STEPS``)."""
    return None


def _run_study(study: Any, steps: Any, **options: Any) -> Any:
    """Call the study runner (``stochastics.study.sst_run.run_study``)."""
    from stochastics.study.sst_run import run_study

    return run_study(study, steps, **options)


def _emit(stage: str, progress: dict | None = None, *, detail_stage: str | None = None,
          detail_progress: dict | None = None) -> None:
    """Log the runner's progress: the stage and step, and the step's counts."""
    counts = detail_progress or progress or {}
    LOG.info("run-study %s %s %s", stage, detail_stage or "", json.dumps(counts, sort_keys=True))


def _study_file(context: ActionContext) -> Path:
    """Return the study file inside the fetched folder, refusing one outside it or absent."""
    folder = context.input("study_folder").resolve()
    path = (folder / context.attributes["study_file"]).resolve()
    if not path.is_relative_to(folder):
        raise ConfigurationError(f"study_file {context.attributes['study_file']!r} must name a file inside the study "
                                 "folder.", data_source="study_folder")
    if not path.is_file():
        raise InputError(f"The study folder holds no study file {context.attributes['study_file']!r}.",
                         data_source="study_folder")
    return path


def _refusal(out_dir: Path) -> str | None:
    """Return the refusal of a run a gate stopped or a step deferred, from its receipt, or None for a finished run."""
    receipt = json.loads((out_dir / "run_receipt.json").read_text("utf-8"))
    stopped = receipt["stopped_at"]
    if stopped is not None:
        failed = [g for g in receipt["gates"] if g.get("grade") == "fail" and g.get("step") == stopped]
        gate = failed[0]["gate"] if failed else "a"
        return f"The study stopped at the {gate} gate in the {stopped} step. {_checks(failed)}".rstrip()
    deferred = [g for g in receipt["gates"] if g.get("retry")]
    if deferred:
        steps = ", ".join(sorted({g["step"] for g in deferred}))
        return f"The study deferred the work of the {steps} step, so its bundle is unfinished. {_checks(deferred)}"
    return None


def _checks(verdicts: list[dict]) -> str:
    """Return each verdict's check, what was found and what to do."""
    return " ".join(f"{g['label']}: {g['detail']} {g['fix']}".strip() for g in verdicts)


def _table(relative: str) -> bool:
    """Return whether a data-folder path is a tables-folder record (the study's tables are published from out_dir)."""
    parent, _, name = relative.rpartition("/")
    return parent in ("", "tables", "out/rainfall") and is_bundle_file(f"out/rainfall/{name}")


def _stage_bundle(study: Any, bundle: Path) -> None:
    """Copy the study's bundle files to ``bundle`` at the paths the bundle reader looks for them."""
    data = study.data_dir
    files = {posix_relative(p, data): p for p in sorted(data.rglob("*"))
             if p.is_file() and not _table(posix_relative(p, data))}
    files = {relative: path for relative, path in files.items() if is_bundle_file(relative)}
    tables = study.tables
    if tables.is_dir():
        files.update({f"out/rainfall/{p.name}": p for p in sorted(tables.iterdir())
                      if p.is_file() and is_bundle_file(f"out/rainfall/{p.name}")})
    if Path(study.geometry).is_file():
        files["geometry.npz"] = Path(study.geometry)
    if study.catalog is not None and Path(study.catalog).is_file():
        files[f"catalog/{Path(study.catalog).name}"] = Path(study.catalog)
    record_path = tables / "normalized_catalog.json"
    record = json.loads(record_path.read_text("utf-8")) if record_path.is_file() else None
    if isinstance(record, dict) and record.get("catalog"):
        home = Path(record["folder"]) if record.get("folder") else Path(study.catalog).parent
        if not home.is_absolute():
            home = data / home
        files[f"catalog/{record['catalog']}"] = home / str(record["catalog"])
    for relative, source in files.items():
        if not source.is_file():
            raise InputError(f"The study wrote no {relative} (expected at {source.name}).", data_source="study_folder")
        target = bundle.joinpath(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    if isinstance(record, dict) and record.get("folder"):
        published = bundle / "out" / "rainfall" / "normalized_catalog.json"
        published.write_text(json.dumps(record | {"folder": None}, indent=1) + "\n", encoding="utf-8", newline="\n")


def run(context: ActionContext) -> None:
    """Run the study and stage its bundle and run record.

    Parameters
    ----------
    context : ActionContext
        The ``run-study`` context: the ``study_folder`` input, the ``study_bundle`` output and the optional
        ``run_record`` output.

    Raises
    ------
    ConfigurationError
        If the study file names a file outside the folder, the runner refuses the study file or a step name, or the
        finished bundle is refused by the bundle reader.
    InputError
        If the folder holds no study file, a gate stopped the run, a step deferred its work, or the study wrote no
        file the bundle needs.
    """
    from stochastics.recipe.study import read_study_bundle
    from stochastics.study.sst_run import load_study

    a = context.attributes
    path = _study_file(context)
    with refusals("the study file"):
        study = load_study(path)
    study.out_dir.mkdir(parents=True, exist_ok=True)
    only = a.get("steps")
    steps = _steps()
    if steps is None:
        from stochastics.study.sst_steps import STEPS as steps
    unknown = sorted(set(only or ()) - {step.name for step in steps})
    if unknown:
        raise ConfigurationError(f"Unknown steps: {unknown}. The steps are {[step.name for step in steps]}.")
    outcomes = _run_study(study, steps, emit=_emit, only=only, force=bool(a["force"]))
    if context.has_output("run_record"):
        record = context.output("run_record")
        record.mkdir(parents=True, exist_ok=True)
        for name in RUN_RECORD_FILES:
            if (study.out_dir / name).is_file():
                shutil.copyfile(study.out_dir / name, record / name)
    refusal = _refusal(study.out_dir)
    if refusal:
        raise InputError(refusal, data_source="study_folder")
    bundle = context.output("study_bundle")
    _stage_bundle(study, bundle)
    with refusals("the study's bundle"):
        try:
            read = read_study_bundle(bundle)
        except FileNotFoundError as error:
            raise InputError(f"The study's bundle is incomplete: {error}", data_source="study_folder") from error
    context.summary.update({"study": study.name, "steps": {o.name: o.state for o in outcomes},
                            "bundle_files": sum(1 for p in bundle.rglob("*") if p.is_file()),
                            "arrival_rate": float(read.arrival_rate)})


SPEC = ActionSpec("run-study", "Run a storm-transposition study and publish its bundle for sample-events.", run)
