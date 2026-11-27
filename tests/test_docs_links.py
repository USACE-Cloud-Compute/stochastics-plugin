"""Every relative link of the documentation names a file of the repository."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.conftest import ROOT

PAGES = sorted([*ROOT.glob("docs/**/*.md"), *ROOT.glob("tutorials/**/*.md"), *ROOT.glob("*.md")])
LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")


def _relative_links(page: Path) -> list[str]:
    text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.DOTALL)
    return [target for target in LINK.findall(text) if not re.match(r"^[a-z][a-z0-9+.-]*:", target)
            and not target.startswith("#")]


def test_the_guide_links_the_migration_guide_and_the_tutorial() -> None:
    links = _relative_links(ROOT / "docs" / "guide" / "index.md")
    assert {"migration.md", "ffrd-tutorial.md"} <= set(links)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.relative_to(ROOT).as_posix())
def test_every_relative_link_resolves(page: Path) -> None:
    targets = [(target, (page.parent / target.split("#", 1)[0]).resolve()) for target in _relative_links(page)]
    # A link that leaves the repository is a route of its GitHub site (for example ../../issues/new), not a file.
    missing = [target for target, path in targets if path.is_relative_to(ROOT.resolve()) and not path.exists()]
    assert not missing, missing
