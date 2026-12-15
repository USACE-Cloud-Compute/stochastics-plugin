"""The public-tree gate: no tracked file names the forbidden term, beyond a baseline that is kept exact.

The package is model-agnostic and is published without reference to any one model's own framework, so its name
(``FORBIDDEN``, compared case-insensitively), the short forms of it and the name written in hexadecimal may not
appear in a tracked file's content or in any tracked path.

The gate runs in listing mode until the tree is clean: ``tests/public_tree_baseline.json`` records, for each file
that still carries the term, how many times it does (content and path together). Every tracked file must carry
exactly its baseline count: a file new to the list or above its count fails, and so does a file that has dropped
below it, so a cleaned file cannot regain the term unnoticed (regenerate the baseline after a sweep). When the
baseline is empty the file is deleted and the gate fails on any match.

Every tracked file is scanned, binary ones included (read byte for byte as Latin-1, so a plain-text occurrence
inside a binary container counts). Compressed content is not decompressed. Symbolic links count their target text,
read from the index so both platforms agree; a submodule is refused. The baseline itself is reviewed in each pull
request's diff: the test does not compare it with the main branch's copy.

``ALLOWED`` names the paths that keep the term on purpose, each with its reason.

To regenerate the baseline after a sweep (it may only lose entries or counts)::

    python tests/test_public_tree.py --write-baseline
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
"""The repository root."""

FORBIDDEN = "hydro" + "logics"
"""The forbidden term, assembled so this file does not carry it."""

BASELINE = Path(__file__).with_name("public_tree_baseline.json")
"""The listing-mode baseline: file path to the number of times it still carries the term."""

ALLOWED: dict[str, str] = {}
"""Paths (a file, or a folder ending in ``/``) that keep the term on purpose, each with its one-line reason."""

SHORT_FORMS = ("pyh" + "cat", "hycs" + "prep")
"""Abbreviations of the term in former file markers and extensions."""

_PATTERN = re.compile("|".join(map(re.escape, (FORBIDDEN, *SHORT_FORMS, FORBIDDEN[1:].encode().hex()))), re.IGNORECASE)


def _allowed(path: str) -> bool:
    return any(path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in ALLOWED)


def count_in(data: bytes) -> int:
    """Return how many times the term occurs in a file's bytes, text or binary."""
    return len(_PATTERN.findall(data.decode("latin-1")))


def tracked_counts(root: Path = ROOT) -> dict[str, int]:
    """Return each tracked file that carries the term, with how many times (content and path)."""
    try:
        listing = subprocess.run(["git", "ls-files", "-s", "-z"], cwd=root, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(f"the public-tree gate needs a git checkout at {root}: {error}") from error
    counts = {}
    for entry in filter(None, listing.split(b"\0")):
        stage, _, path_bytes = entry.partition(b"\t")  # "<mode> <object> <stage>", a tab, the path
        mode = stage.split(b" ")[0]
        path = path_bytes.decode("utf-8", errors="surrogateescape")  # git -z writes paths unquoted, as UTF-8
        if _allowed(path):
            continue
        if mode == b"160000":
            raise RuntimeError(f"{path} is a submodule; the public-tree gate cannot scan it")
        count = len(_PATTERN.findall(path))
        if mode == b"120000":
            count += count_in(subprocess.run(["git", "cat-file", "-p", f":{path}"], cwd=root, capture_output=True,
                                             check=True).stdout)
        elif (root / path).is_file():
            count += count_in((root / path).read_bytes())
        if count:
            counts[path] = count
    return counts


def tracked_paths(root: Path = ROOT) -> set[str]:
    """Return every path this checkout tracks."""
    listing = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True).stdout
    return {path.decode("utf-8", errors="surrogateescape") for path in filter(None, listing.split(b"\0"))}


def differences(counts: dict[str, int], baseline: dict[str, int], tracked: set[str] | None = None) -> list[str]:
    """Return every file whose count is not its baseline count, described.

    With ``tracked``, a baseline entry for a path this checkout does not track is ignored: a partial copy of the
    tree (the Linux image's, which tracks only what it copied) is checked on what it holds.
    """
    found = []
    listed = {path for path in baseline if tracked is None or path in tracked}
    for path in sorted(set(counts) | listed):
        now, was = counts.get(path, 0), baseline.get(path, 0)
        if now > was:
            found.append(f"{path}: {now} occurrences, baseline {was} (a new reference)")
        elif now < was:
            found.append(f"{path}: {now} occurrences, baseline {was} (lower the baseline: --write-baseline)")
    return found


def test_a_short_form_or_a_hexadecimal_spelling_is_counted() -> None:
    for text in (SHORT_FORMS[0].upper() + "LG", "." + SHORT_FORMS[0] + "lg", FORBIDDEN.capitalize().encode().hex()):
        assert count_in(f'MARK = "{text}"'.encode()) == 1, text


def test_every_tracked_file_carries_exactly_its_baseline_count():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else {}
    found = differences(tracked_counts(), baseline, tracked_paths())
    assert not found, "The forbidden term against the baseline: " + "; ".join(found)


def test_a_new_reference_and_a_stale_baseline_entry_are_both_reported():
    found = differences({"a.py": 2, "b.py": 1}, {"a.py": 1, "c.py": 3})
    assert found == ["a.py: 2 occurrences, baseline 1 (a new reference)",
                     "b.py: 1 occurrences, baseline 0 (a new reference)",
                     "c.py: 0 occurrences, baseline 3 (lower the baseline: --write-baseline)"]


def test_a_partial_copy_of_the_tree_is_checked_on_what_it_tracks():
    assert differences({"a.py": 1}, {"a.py": 1, "c.py": 3}, tracked={"a.py"}) == []


def test_the_term_is_counted_in_binary_content_and_in_any_case():
    assert count_in(b"\x00\x01PAR1" + FORBIDDEN.upper().encode() + b"\xff\xfe" + FORBIDDEN.encode()) == 2


def test_every_allowed_path_exists_and_gives_a_reason():
    for entry, reason in ALLOWED.items():
        assert reason.strip(), entry
        assert (ROOT / entry.rstrip("/")).exists(), f"{entry} is allowed but does not exist"


if __name__ == "__main__":
    if sys.argv[1:] != ["--write-baseline"]:
        sys.exit(__doc__)
    old = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else {}
    new = tracked_counts()
    if old:
        risen = {p: c for p, c in new.items() if c > old.get(p, 0)}
        if risen:
            sys.exit(f"refusing to raise the baseline: {sorted(risen)}")
    if new:
        BASELINE.write_text(json.dumps(dict(sorted(new.items())), indent=1) + "\n", encoding="utf-8", newline="\n")
    else:
        BASELINE.unlink(missing_ok=True)
    print(f"{BASELINE.name}: {len(new)} files, {sum(new.values())} occurrences")
