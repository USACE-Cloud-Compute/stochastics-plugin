"""The public-tree gate: no tracked file names the forbidden term, beyond a baseline that only shrinks.

The package is model-agnostic and is published without reference to any one model's own framework, so one term
(``FORBIDDEN``, compared case-insensitively) may not appear in a tracked text file's content or in any tracked path.

The gate runs in listing mode until the tree is clean: ``tests/public_tree_baseline.json`` records, for each file
that still carries the term, how many times it does (content and path together). A file absent from the baseline
must carry none, and a listed file may carry no more than its baseline count. The baseline only shrinks. When it is
empty the file is deleted and the gate fails on any match.

``ALLOWED`` names the paths that keep the term on purpose, each with its reason. Binary files are not scanned (the
same rule as ``git grep -I``: a NUL byte in the first 8,000 bytes).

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

ALLOWED: dict[str, str] = {
    "tests/public_tree_baseline.json": "the listing-mode baseline names the files that still carry the term",
}
"""Paths (a file, or a folder ending in ``/``) that keep the term on purpose, each with its one-line reason."""

_PATTERN = re.compile(re.escape(FORBIDDEN), re.IGNORECASE)


def _allowed(path: str) -> bool:
    return any(path == entry or (entry.endswith("/") and path.startswith(entry)) for entry in ALLOWED)


def tracked_counts() -> dict[str, int]:
    """Return each tracked file that carries the term, with how many times (content and path)."""
    try:
        listing = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(f"the public-tree gate needs a git checkout at {ROOT}: {error}") from error
    counts = {}
    for path in filter(None, listing.decode("utf-8").split("\0")):
        if _allowed(path):
            continue
        count = len(_PATTERN.findall(path))
        file = ROOT / path
        if file.is_file():
            data = file.read_bytes()
            if b"\0" not in data[:8000]:
                count += len(_PATTERN.findall(data.decode("utf-8", errors="replace")))
        if count:
            counts[path] = count
    return counts


def test_no_tracked_file_carries_the_term_beyond_the_baseline():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else {}
    grown = {path: (count, baseline.get(path, 0)) for path, count in tracked_counts().items()
             if count > baseline.get(path, 0)}
    assert not grown, ("New references to the forbidden term (file: now, baseline): "
                       + "; ".join(f"{path}: {now}, {was}" for path, (now, was) in sorted(grown.items())))


def test_every_allowed_path_exists_and_gives_a_reason():
    for entry, reason in ALLOWED.items():
        assert reason.strip(), entry
        assert (ROOT / entry.rstrip("/")).exists(), f"{entry} is allowed but does not exist"


if __name__ == "__main__":
    if sys.argv[1:] != ["--write-baseline"]:
        sys.exit(__doc__)
    old = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.is_file() else None
    new = tracked_counts()
    if old is not None:
        risen = {p: c for p, c in new.items() if c > old.get(p, 0)}
        if risen:
            sys.exit(f"refusing to raise the baseline: {sorted(risen)}")
    BASELINE.write_text(json.dumps(dict(sorted(new.items())), indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{BASELINE.name}: {len(new)} files, {sum(new.values())} occurrences")
