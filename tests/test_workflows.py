"""The GitHub workflows: actions pinned by commit, no secret but the job token, and the image published on release.

The image workflow (``.github/workflows/image.yml``) builds the runtime image, checks it, builds and runs the test
target, and pushes it to GHCR only for a published release whose tag is ``v`` plus the package version. It uses only
``GITHUB_TOKEN`` (``packages: write``); the repository holds no other secret.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = [ROOT / ".github" / "workflows" / "image.yml"]
"""The workflows this file checks; ``ci.yml``, which runs the test suite, is checked with its own change."""
IMAGE = ROOT / ".github" / "workflows" / "image.yml"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_every_action_is_pinned_by_commit(path: Path) -> None:
    uses = re.findall(r"^\s*-?\s*uses:\s*(\S+)", _text(path), flags=re.MULTILINE)
    loose = [u for u in uses if not u.startswith("./") and not re.search(r"@[0-9a-f]{40}$", u)]
    assert not loose, loose


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_no_secret_but_the_job_token(path: Path) -> None:
    secrets = set(re.findall(r"secrets\.([A-Za-z_][A-Za-z0-9_]*)", _text(path)))
    assert secrets <= {"GITHUB_TOKEN"}, secrets


def test_the_image_is_published_on_release_only() -> None:
    text = _text(IMAGE)
    on = text[text.index("\non:"):text.index("\npermissions:")]
    assert re.search(r"release:\s*\n\s*types:\s*\[published\]", on)
    assert "workflow_dispatch" in on
    assert not re.search(r"^\s*(push|pull_request|schedule):", on, flags=re.MULTILINE)
    assert re.search(r"packages:\s*write", text) and re.search(r"contents:\s*read", text)
    # The push runs for a published release only, after the tag is checked against the package version.
    assert "github.event_name == 'release'" in text
    assert "stochastics_plugin.__version__" in text and "github.event.release.tag_name" in text


def test_the_image_is_checked_before_it_is_pushed() -> None:
    text = _text(IMAGE)
    order = [text.index(step) for step in ("--target runtime", "--self-check", "--target test", "docker push")]
    assert order == sorted(order)
    assert "ghcr.io/usace-cloud-compute/stochastics-plugin" in text
