"""Math in the Markdown documents uses the one form GitHub renders verbatim.

GitHub applies Markdown backslash escapes inside ``$$ ... $$`` blocks and bare ``$ ... $`` spans, so ``\\{``, ``\\,``
and ``\\\\`` are lost and ``_`` can turn into emphasis. Two forms pass through untouched: a fenced block whose
language is ``math`` for display math, and ``$`` followed by a backtick code span for inline math. The documents
use only those (the Stochastics package's documentation follows the same convention). The plugin's documents carry
no math today; this test keeps any that is added renderable.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
"""The repository root."""

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
"""The opening or closing line of a fenced code block."""

CODE_SPAN = re.compile(r"(`+)(?!`)(.+?)(?<!`)\1(?!`)")
"""An inline code span."""

MATH_SPAN = re.compile(r"\$`[^`]+?`\$")
"""Inline math in the accepted form."""

DISPLAY = re.compile(r"\$\$")
"""A ``$$`` display-math delimiter."""

INLINE = re.compile(r"(?<![\\$])\$(?![\s$\d])((?:\\.|[^\\$])+?)(?<!\s)\$(?!\$)")
"""A bare inline ``$ ... $`` span (a dollar amount such as ``$5`` does not open one)."""


def _markdown() -> list[str]:
    """Return the tracked Markdown files outside the fixture data."""
    if not (ROOT / ".git").exists():
        pytest.skip("The docs-math check reads the git checkout, and this tree is not one (the test image).")
    listing = subprocess.run(["git", "ls-files", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True)
    return sorted(path for path in listing.stdout.splitlines() if (ROOT / path).is_file())


def problems(text: str) -> list[str]:
    """Return one line per math form GitHub would mangle, outside fenced code and code spans."""
    found, fence = [], None
    for number, line in enumerate(text.splitlines(), 1):
        opening = FENCE.match(line)
        if opening:
            marker = opening.group(1)
            if fence is None:
                fence = marker
            elif marker.startswith(fence[0]) and len(marker) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        prose = CODE_SPAN.sub("", MATH_SPAN.sub("", line))
        if DISPLAY.search(prose):
            found.append(f"{number}: $$ display math (use a ```math fence)")
        elif INLINE.search(prose):
            found.append(f"{number}: bare inline math (use $`...`$)")
    return found


def test_documents_use_the_github_math_forms() -> None:
    """No tracked Markdown file writes ``$$`` blocks or bare inline ``$ ... $`` math."""
    bad = [f"{path}:{line}" for path in _markdown()
           for line in problems((ROOT / path).read_text(encoding="utf-8-sig"))]
    assert not bad, "Math GitHub does not render verbatim:\n  " + "\n  ".join(bad)


@pytest.mark.parametrize("text", ["$$\nx^2\n$$", "the rate $\\lambda_k$ per year"])
def test_refused_forms_are_caught(text: str) -> None:
    """Both mangled forms are reported."""
    assert problems(text)


@pytest.mark.parametrize("text", [
    "```math\n\\lambda = \\{1, 2\\}\n```", "the rate $`\\lambda_k`$ per year", "costs $5 and $10",
    "`echo $HOME $PATH`", "```bash\nexport A=$B$C\n```",
])
def test_accepted_forms_pass(text: str) -> None:
    """Fenced math, code-span math, dollar amounts and code are accepted."""
    assert not problems(text)
