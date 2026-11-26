"""``run-study``: run a storm-transposition study and publish its bundle.

Engine calls: ``stochastics.study.sst_run.load_study`` on the study file of the fetched ``study_folder`` (its paths
resolve relative to it, so they name the folder's files), ``stochastics.study.sst_run.run_study`` with the study's own
steps (``stochastics.study.sst_steps.STEPS``), and ``stochastics.recipe.study.read_study_bundle``, which checks the
bundle before it is published.

The ``study_bundle`` output is the study arm's bundle (Stochastics contracts Section 50): the bundle files of the
study's data folder (``stochastics_plugin.bundle.is_bundle_file``), its working arrays and step stamps left out. When
the study's out folder lies outside its data folder, the out folder's ``rainfall`` tables are published under
``out/rainfall``, where the bundle reader looks for them. ``sample-events`` with ``transposition_generator:
study-recipe`` reads the published folder as its ``study_bundle`` input. The optional ``run_record`` output holds the
run's report page and receipts.

A gate that fails stops the runner (its later steps are not run, the report page still is); the action then refuses
the run with the gate, the step and each failing check, and publishes nothing.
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


def _stopped(out_dir: Path) -> str | None:
    """Return the refusal of a run a gate stopped, from its receipt, or None for a run that went on."""
    receipt = json.loads((out_dir / "run_receipt.json").read_text("utf-8"))
    if receipt["stopped_at"] is None:
        return None
    failed = [g for g in receipt["gates"] if g.get("grade") == "fail"]
    checks = " ".join(f"{g['label']}: {g['detail']} {g['fix']}" for g in failed)
    gate = failed[0]["gate"] if failed else "a"
    return f"The study stopped at the {gate} gate in the {receipt['stopped_at']} step. {checks}".rstrip()


def _bundle_files(data_dir: Path, out_dir: Path) -> dict[str, Path]:
    """Return the bundle's published path to its file: the data folder's bundle files, and an outside out folder's
    rainfall tables under ``out/rainfall``."""
    files = {posix_relative(p, data_dir): p for p in sorted(data_dir.rglob("*")) if p.is_file()}
    if not out_dir.resolve().is_relative_to(data_dir.resolve()) and (out_dir / "rainfall").is_dir():
        files.update({f"out/rainfall/{posix_relative(p, out_dir / 'rainfall')}": p
                      for p in sorted((out_dir / "rainfall").rglob("*")) if p.is_file()})
    return {relative: path for relative, path in files.items() if is_bundle_file(relative)}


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
        If the folder holds no study file, or a gate stopped the run.
    """
    from stochastics.recipe.study import read_study_bundle
    from stochastics.study.sst_run import load_study

    a = context.attributes
    path = _study_file(context)
    with refusals("the study file"):
        study = load_study(path)
    study.out_dir.mkdir(parents=True, exist_ok=True)
    only = a.get("steps")
    with refusals("the study run"):
        outcomes = _run_study(study, _steps(), emit=_emit, only=only, force=bool(a["force"]))
    if context.has_output("run_record"):
        record = context.output("run_record")
        record.mkdir(parents=True, exist_ok=True)
        for name in RUN_RECORD_FILES:
            if (study.out_dir / name).is_file():
                shutil.copyfile(study.out_dir / name, record / name)
    refusal = _stopped(study.out_dir)
    if refusal:
        raise InputError(refusal, data_source="study_folder")
    bundle = context.output("study_bundle")
    for relative, source in _bundle_files(study.data_dir, study.out_dir).items():
        target = bundle.joinpath(*relative.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    with refusals("the study's bundle"):
        read = read_study_bundle(bundle)
    context.summary.update({"study": study.name, "steps": {o.name: o.state for o in outcomes},
                            "bundle_files": sum(1 for p in bundle.rglob("*") if p.is_file()),
                            "arrival_rate": float(read.arrival_rate)})


SPEC = ActionSpec("run-study", "Run a storm-transposition study and publish its bundle for sample-events.", run)
