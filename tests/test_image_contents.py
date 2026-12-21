"""The test image holds every repository path the test suite reads, and every top-level document."""

from __future__ import annotations

import re
import subprocess

from tests.conftest import ROOT

READ = re.compile("ROOT" + r' / "([^"/]+)')
"""A top-level repository path a test module reads."""


def test_the_test_stage_copies_every_repository_path_the_tests_read() -> None:
    # Arrange: the paths the Dockerfile's test stage copies, the paths the test modules read from the checkout, and
    # the top-level documents, which the README and the docs link to.
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    stage = dockerfile.split("FROM base AS test")[1].split("FROM base AS runtime")[0]
    copied: set[str] = set()
    for line in stage.splitlines():
        if line.startswith("COPY --chown="):
            copied.update(line.split()[2:-1])
    read: set[str] = set()
    for path in sorted((ROOT / "tests").glob("*.py")):
        read.update(READ.findall(path.read_text(encoding="utf-8")))
    # Only tracked documents: a local, git-ignored note is not part of the repository.
    tracked = subprocess.run(["git", "ls-files", "--", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True)
    read.update(name for name in tracked.stdout.splitlines() if "/" not in name)

    # Act: the stage makes its own repository with ``git init``, so ``.git`` is not copied.
    missing = sorted(read - copied - {".git"})

    # Assert
    assert not missing, f"The test stage of the Dockerfile does not copy: {', '.join(missing)}"
