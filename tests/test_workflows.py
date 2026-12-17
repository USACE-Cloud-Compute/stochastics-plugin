"""The GitHub workflows: actions pinned by commit, no secret but the job token, the suite on every pull request into
main, and the image published on release.

The ``ci`` workflow (``.github/workflows/ci.yml``) runs on every pull request into main and on demand; its ``ci passed``
job fails unless every other job passed, so one check can guard main.

The image workflow (``.github/workflows/image.yml``) builds the runtime image, checks it, builds and runs the test
target, and pushes it to GHCR only for a published release whose tag is ``v`` plus the package version. It uses only
``GITHUB_TOKEN`` (``packages: write``); the repository holds no other secret.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
IMAGE = ROOT / ".github" / "workflows" / "image.yml"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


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


def test_ci_runs_on_every_pull_request_into_main() -> None:
    text = _text(CI)
    on = text[text.index("\non:"):text.index("\npermissions:")]
    assert re.search(r"pull_request:\s*\n\s*branches:\s*\[main\]", on)
    assert "workflow_dispatch" in on
    assert not re.search(r"^\s*(push|schedule):", on, flags=re.MULTILINE)


def test_ci_passes_only_when_every_job_passed() -> None:
    jobs = _text(CI).split("\njobs:\n", 1)[1]
    names = re.findall(r"^  ([a-z-]+):$", jobs, flags=re.MULTILINE)
    last = jobs[jobs.index("\n  passed:\n"):]
    needs = re.search(r"needs: \[([^\]]*)\]", last)
    assert needs is not None
    assert sorted(needs.group(1).split(", ")) == sorted(set(names) - {"passed"})
    assert "name: ci passed" in last and "if: always()" in last and "needs.*.result" in last
    # No other job may be skipped by a condition: a skipped job would be no evidence.
    assert not re.search(r"^    if:", jobs[:jobs.index("\n  passed:\n")], flags=re.MULTILINE)


def test_the_image_is_published_on_release_only() -> None:
    text = _text(IMAGE)
    on = text[text.index("\non:"):text.index("\npermissions:")]
    assert re.search(r"release:\s*\n\s*types:\s*\[published\]", on)
    assert "workflow_dispatch" in on
    assert not re.search(r"^\s*(push|pull_request|schedule):", on, flags=re.MULTILINE)
    assert re.search(r"packages:\s*write", text) and re.search(r"contents:\s*read", text)
    # The push runs for a published release only, after the tag and the changelog are checked against the version.
    assert re.search(r"- name: Push\n\s+if: github\.event_name == 'release'\n", text)
    version_step = _step(text, "Read the version and check the release tag")
    assert "stochastics_plugin.__version__" in version_step and "github.event.release.tag_name" in version_step
    assert '[ "${TAG}" != "v${version}" ]' in version_step and "exit 1" in version_step
    assert "^## ${version} - [0-9]{4}-[0-9]{2}-[0-9]{2}$" in version_step


def test_the_image_carries_the_organizations_tags() -> None:
    push = _step(_text(IMAGE), "Push")
    # Every release: the version and the commit, plain and with the architecture suffix.
    assert 'tags="${VERSION} ${VERSION}-amd64 sha-${GITHUB_SHA::12} ${GITHUB_SHA}-amd64"' in push
    # The moving tags follow a full release only, so a pre-release never becomes `latest`.
    moving = push[push.index('if [ "${PRERELEASE}" != "true" ]; then'):push.index("fi\n")]
    assert "${VERSION%.*}-amd64 ${VERSION%%.*}-amd64 latest-amd64 latest" in moving
    assert "github.event.release.prerelease" in push
    assert "--platform linux/amd64" in _step(_text(IMAGE), "Build the runtime image")


def _step(text: str, name: str) -> str:
    """The text of one step, from its name to the next step."""
    start = text.index(f"- name: {name}")
    end = text.find("\n      - ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def test_the_image_is_checked_before_it_is_pushed() -> None:
    text = _text(IMAGE)
    order = [text.index(step) for step in ("--target runtime", "--self-check", "--target test", "docker push")]
    assert order == sorted(order)
    assert "ghcr.io/usace-cloud-compute/stochastics-plugin" in text
