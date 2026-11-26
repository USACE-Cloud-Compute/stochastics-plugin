"""The release's version is one value everywhere: the package, the changelog, the image labels and the manifest."""

from __future__ import annotations

import json
import re
from pathlib import Path

import stochastics_plugin

ROOT = Path(__file__).resolve().parents[1]
VERSION = re.compile(r"^\d+\.\d+\.\d+$")


def test_the_package_version_is_a_release() -> None:
    assert VERSION.match(stochastics_plugin.__version__), stochastics_plugin.__version__


def test_the_newest_changelog_section_is_this_version() -> None:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = next(line for line in text.splitlines() if line.startswith("## "))
    assert re.match(rf"^## {re.escape(stochastics_plugin.__version__)}( |$)", heading), heading


def test_the_image_labels_its_version() -> None:
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    runtime = text[text.index("FROM base AS runtime"):]
    assert "ARG VERSION" in runtime
    assert 'org.opencontainers.image.version="${VERSION}"' in runtime


def test_the_plugin_manifest_names_this_versions_image() -> None:
    manifest = json.loads((ROOT / "manifests" / "plugin" / "stochastics-plugin.json").read_text(encoding="utf-8"))
    image = "ghcr.io/usace-cloud-compute/stochastics-plugin"
    assert manifest["image_and_tag"] == f"{image}:{stochastics_plugin.__version__}"


def test_the_citation_names_this_version() -> None:
    text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    assert f'version: "{stochastics_plugin.__version__}"' in text


def test_the_readme_names_this_version() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"`stochastics-plugin` {stochastics_plugin.__version__}," in text
