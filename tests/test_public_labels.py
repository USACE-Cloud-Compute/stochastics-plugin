"""Public text cites no internal labels, private paths or working records.

The repository is public: its comments, docstrings, string literals, documentation, manifests, payloads and build
files are read by people who never saw the planning that produced them. This gate scans every tracked text file
(Python comments and string literals, docstrings included; the whole text of Markdown, YAML, TOML, JSON, Dockerfile,
environment and git attribute files) and refuses:

* tracker identifiers (``HYDRO-`` and a number), except where a stub names the issue that delivers the missing
  function, which the plugin's stub rule requires (``docs/stubs.md``);
* development-session codes and branch names of working branches (``A-S3``, ``o3/plugin-round3``), program gap and
  rule labels (``G5``, ``R3``) and decision labels (``decision D4``, a bare ``D21``);
* planning vocabulary (program plan, workstream, cut-over, orchestrator, numbered waves and rounds);
* decision-log phrasing ("owner decision", "owner answer", "owner-accepted", "(owner, ..."), which records who
  decided instead of why the code is as it is;
* names of AI assistants or their tooling, and "AI-generated" markers;
* narration that describes the plugin or the package relative to the code it was derived from ("the oracle",
  "the port", "engine-bound");
* absolute Windows paths (``C:\\`` or ``C:/``), which name one machine;
* references to the maintainers' working records (the backlog, progress logs, hand-over notes, the program
  repository), which are not part of the repository;
* development-log dates (2025 or later) in comments and Markdown: a comment states why the code is as it is, and the
  history belongs to version control. Dates in string literals and JSON are data (the fixed ``.grid`` modified time
  of the samples) and are not refused.

Two areas are not scanned: ``CLAUDE.md``, a local development-environment instruction file the repository does
not track, and ``docs/parity/``, the parity inventory, whose issue mapping and row labels are its
content. The test fixtures' data files (``tests/fixtures/**`` other than their READMEs and generator scripts) are
product-written bytes and are not scanned either.

Accepted findings live in ``ALLOWED`` with the reason each one is acceptable.
"""

from __future__ import annotations

import io
import re
import subprocess
import tokenize
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
"""The repository root."""

SELF = "tests/test_public_labels.py"
"""This gate, which names the refused labels in order to test its patterns; never scanned."""

NOT_SCANNED = ("CLAUDE.md", "docs/parity/")
"""Tracked paths (a file, or a directory prefix ending in ``/``) the gate leaves alone; the module docstring says
why."""

LABELS: dict[str, re.Pattern[str]] = {
    "issue identifier": re.compile(r"\bHYDRO-\d+\b"),
    "session code": re.compile(r"\bA-S\d+\b|\bA-G\b|\bB-[A-Z]+\d+\b|\bS-R\b|(?<![\w/.:-])[a-z]\d/[a-z][\w.-]*"),
    "program label": re.compile(r"\b[GHNR]\d{1,2}\b"),
    "decision label": re.compile(r"(?i:\bdecisions?\s+D\d+\b)|\bD[1-9]\b|\bD[12]\d\b"),
    "planning vocabulary": re.compile(
        r"(?i)\bcut-over\b|\bparity port\b|\bprogram plan\b|\bworkstreams?\b|\borchestrators?\b|\bwaves? \d+\b"
        r"|\bround \d+\b"),
    "decision-log phrasing": re.compile(
        r"(?i)\bowner(?:'s)? (?:decision|decided|answer|review|ruling)s?\b|\bowner-accepted\b|\(owner,"
        r"|\bratified\b"),
    "assistant name": re.compile(r"(?i)\b(?:claude|codex|chatgpt|copilot|superpowers)\b|\bAI-generated\b"),
    "derivation narration": re.compile(r"(?i)\boracles?\b|\bengine-bound\b|\bthe port\b"),
    "Windows path": re.compile(r"(?<![A-Za-z0-9?])[A-Za-z]:[\\/]"),
    "working record": re.compile(
        r"\bBACKLOG\b|\bPROGRESS\.md\b|\bNEXT-SESSION\b|\bWEEKLY-PLAN\b|\bHydro-Program\b"
        r"|(?i:\bhand-?(?:over|off) notes?\b|\bwork(?:ing)? log\b)"),
}
"""Labels refused anywhere in scanned text."""

LOG_DATE = re.compile(r"\b20(?:2[5-9]|[3-9]\d)-[01]\d-[0-3]\d\b")
"""A development-log date, refused inside comments and Markdown."""

SUFFIXES = (".py", ".md", ".yml", ".yaml", ".toml", ".json", ".txt", ".env", ".cff")
"""Tracked file types the gate scans, besides ``NAMES``."""

NAMES = ("Dockerfile", ".dockerignore", ".gitignore", ".gitattributes")
"""Tracked files without a scanned suffix that the gate scans by name."""

ALLOWED: dict[tuple[str, str], str] = {
    (".gitignore", "codex"):
        "Ignore rules must name the local tooling paths they exclude from version control.",
    (".gitignore", "claude"):
        "Ignore rules must name the local tooling paths they exclude from version control.",
    (".gitignore", "superpowers"):
        "Ignore rules must name the local tooling paths they exclude from version control.",
    (".gitignore", "copilot"):
        "Ignore rules must name the local tooling paths they exclude from version control.",
    ("tools/cccli/upstream-reports/cloudcompute.md", "s:\\"):
        "The unchanged upstream diff contains the Go format string %s followed by a colon and newline escape.",
    ("docs/stubs.md", "HYDRO-2311"): "The stub table names the issue that delivers the missing function (stub rule).",
    ("docs/stubs.md", "HYDRO-2360"): "The stub table names the issue that delivers the missing function (stub rule).",
    ("docs/stubs.md", "HYDRO-2361"): "The stub table names the issue that delivers the missing function (stub rule).",
    ("docs/stubs.md", "HYDRO-2364"): "The stub table names the issue that delivers the missing function (stub rule).",
    ("docs/stubs.md", "HYDRO-2367"): "The stub table names the issue that delivers the missing function (stub rule).",
    ("docs/stubs.md", "HYDRO-5551"): "The stub table names the issue that delivers the missing function (stub rule).",
    ("src/stochastics_plugin/actions/_sst_events.py", "HYDRO-2311"):
        "The event-sampler stub names the issue that delivers the missing modes (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-2360"):
        "ENGINE_EXPORTERS and NORMALIZATION_EXPORTERS carry the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-2361"):
        "ENGINE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-2362"):
        "ENGINE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-2363"):
        "ENGINE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-2364"):
        "ENGINE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-2367"):
        "ENGINE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-4004"):
        "ENGINE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/actions/export_event.py", "HYDRO-5551"):
        "GAGE_EXPORTERS carries the issue the stub message names (stub rule).",
    ("src/stochastics_plugin/errors.py", "HYDRO-2362"):
        "The docstring example of the issue argument every stub message names (stub rule).",
    ("tests/test_actions.py", "HYDRO-2362"): "The stub test checks that the message names the issue (stub rule).",
    ("tests/test_exit_codes.py", "HYDRO-2362"): "The stub tests check that the message names the issue (stub rule).",
    ("tests/test_export_formats.py", "HYDRO-2362"):
        "The stub test checks that the message names the issue (stub rule).",
}
"""Accepted ``(path, matched text)`` findings, each mapped to the reason the text is acceptable."""


def _scanned(path: str) -> bool:
    """Return True for a tracked path the gate scans."""
    if path == SELF or any(path == skip or (skip.endswith("/") and path.startswith(skip)) for skip in NOT_SCANNED):
        return False
    if path.startswith("tests/fixtures/") and not path.endswith((".md", ".py")):
        return False
    return path.endswith(SUFFIXES) or path.rsplit("/", 1)[-1] in NAMES


def _tracked() -> list[str]:
    """Return the tracked files the gate scans, relative to the root, in sorted order."""
    # The gate scans exactly what git tracks, so it needs git and the repository's metadata. The test image holds
    # neither (it copies the tests, payloads and manifests only), so there the gate is skipped; it runs on every
    # checkout, CI's test job included.
    if not (ROOT / ".git").exists():
        pytest.skip("The public-label gate reads the git checkout, and this tree is not one (the test image).")
    try:
        listing = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    except FileNotFoundError:
        pytest.fail("The public-label gate lists the tracked files with git, and git is not on PATH.", pytrace=False)
    except subprocess.CalledProcessError as error:
        pytest.fail(f"The public-label gate needs a git checkout at {ROOT}; git ls-files failed: "
                    f"{error.stderr.strip()}", pytrace=False)
    return sorted(path for path in listing.stdout.splitlines() if _scanned(path) and (ROOT / path).is_file())


def _python_parts(text: str) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Return ``(comments, strings)`` of a Python source as ``(first line, text)`` pairs."""
    comments, strings = [], []
    string_types = {tokenize.STRING} | {getattr(tokenize, name) for name in ("FSTRING_MIDDLE", "TSTRING_MIDDLE")
                                        if hasattr(tokenize, name)}
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            comments.append((token.start[0], token.string))
        elif token.type in string_types:
            strings.append((token.start[0], token.string))
    return comments, strings


def _hash_comments(text: str) -> list[tuple[int, str]]:
    """Return ``(line, comment)`` for the ``#`` comments of a YAML, TOML, Dockerfile or other hash-comment file."""
    parts = []
    for number, line in enumerate(text.split("\n"), 1):
        match = re.search(r"(?:^|\s)(#.*)$", line)
        if match:
            parts.append((number, match.group(1)))
    return parts


def _findings(path: str) -> list[tuple[int, str, str]]:
    """Return ``(line, kind, matched text)`` for every label in one file."""
    text = (ROOT / path).read_bytes().decode("utf-8-sig")
    if path.endswith(".py"):
        comments, strings = _python_parts(text)
        prose = comments + strings
        dated = comments
    else:
        prose = [(1, text)]
        dated = [(1, text)] if path.endswith(".md") else [] if path.endswith(".json") else _hash_comments(text)
    found = []
    for start, part in prose:
        for kind, pattern in LABELS.items():
            for match in pattern.finditer(part):
                found.append((start + part.count("\n", 0, match.start()), kind, match.group(0)))
    for start, part in dated:
        for match in LOG_DATE.finditer(part):
            found.append((start + part.count("\n", 0, match.start()), "log date", match.group(0)))
    return found


def test_public_text_cites_no_internal_labels() -> None:
    """No tracked source, document, manifest, payload or build file carries an internal label."""
    problems = [f"{path}:{line}: {kind}: {text!r}"
                for path in _tracked()
                for line, kind, text in _findings(path)
                if (path, text) not in ALLOWED]
    assert not problems, "Internal labels in public text:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("sample, kind", [
    ("tracked as HYDRO-4004", "issue identifier"),
    ("# see A-S12 for the history", "session code"),
    ("the B-HF1 copy", "session code"),
    ("built from branch o3/plugin-round3", "session code"),
    ("on `s4/w5-cc-per-event`", "session code"),
    ("planned in Stochastics (G5)", "program label"),
    ("R3: the samplers are frozen", "program label"),
    ("program decision D4", "decision label"),
    ("decisions D21/D22 supersede it", "decision label"),
    ("after the cut-over", "planning vocabulary"),
    ("the program plan's Workstream E", "planning vocabulary"),
    ("the round 3 receipt", "planning vocabulary"),
    ("(owner decision, 2026-10-23)", "decision-log phrasing"),
    ("contract owner answer 10", "decision-log phrasing"),
    ("the owner-accepted input contract", "decision-log phrasing"),
    ("(owner, 2026-10-22)", "decision-log phrasing"),
    ("the Codex review", "assistant name"),
    ("`CLAUDE.md` lists the commands", "assistant name"),
    ("docs/superpowers/specs/x.md", "assistant name"),
    ("replays the C# oracle", "derivation narration"),
    ("the port of SLAM-SIGSIM", "derivation narration"),
    ("C:\\GIT\\Stochastics", "Windows path"),
    ("--repository C:/GIT/Stochastics", "Windows path"),
    ("recorded in BACKLOG.md", "working record"),
    ("see the hand-over note", "working record"),
])
def test_patterns_catch_known_labels(sample: str, kind: str) -> None:
    """Each refused label kind matches a representative sample."""
    assert LABELS[kind].search(sample)


@pytest.mark.parametrize("sample", [
    "s3://noaa-nws-aorc-v1-1-1km", "https://dot.net/v1/dotnet-install.sh", "aorc-v1.1-1km/1980.zarr", "D72 storms",
    "storm_duration_hours (D)", "<D>hr-events/collection.json", "Amazon S3 store", "cc-standards STD-PLG-011",
    "HEC-HMS hand-off of a Mode 2 event", "boto3.session.Session", "an AWS session token", "SHA-256",
    "the HYDRO issue that delivers it", "R x E rows", "a 4-km grid", "the owner of the data source",
    "https://example.org/x", "PROGRESS_SECONDS", "x/y coordinates",
])
def test_patterns_spare_ordinary_text(sample: str) -> None:
    """Ordinary technical text matches no label pattern."""
    assert not [kind for kind, pattern in LABELS.items() if pattern.search(sample)]


def test_log_dates_spare_data_dates() -> None:
    """Data dates in the AORC record are not development-log dates."""
    assert not LOG_DATE.search("# A storm from 2000-12-31 23:00 to 2024-06-10")
    assert LOG_DATE.search("# measured 2026-10-01")


def test_json_dates_are_data() -> None:
    """A date in a JSON file (a sample's fixed ``.grid`` modified time) is not a log date."""
    assert not [kind for _, kind, _ in _findings("payloads/hec-exports.payload.json") if kind == "log date"]


def test_skipped_areas_are_not_scanned() -> None:
    """The instruction file, the parity inventory and fixture data are left alone; their READMEs are scanned."""
    assert not _scanned("CLAUDE.md")
    assert not _scanned("docs/parity/storm-cloud-parity.md")
    assert not _scanned("tests/fixtures/six-storm/seeds.json")
    assert _scanned("tests/fixtures/six-storm/README.md")
    assert _scanned("Dockerfile")
    assert not _scanned(SELF)


def test_allowed_entries_give_reasons() -> None:
    """Every accepted finding explains itself, and its file is still scanned."""
    assert all(reason.strip() for reason in ALLOWED.values())
    tracked = set(_tracked())
    assert not [path for path, _ in ALLOWED if path not in tracked]


def test_allowed_entries_are_still_needed() -> None:
    """An accepted finding that no longer occurs is removed from ``ALLOWED``."""
    _tracked()  # skips where there is no checkout to read
    stale = [key for key in ALLOWED
             if not any(text == key[1] for _, _, text in _findings(key[0]))]
    assert not stale, f"Stale ALLOWED entries: {stale}"
