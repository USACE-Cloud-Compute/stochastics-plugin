"""Documentation gate: every public object carries a complete NumPy-style docstring.

Public objects are the functions and classes named in each module's ``__all__``, together with the methods,
properties, classmethods and staticmethods those classes define. Every module of the plugin declares ``__all__``
(the underscore-prefixed action helpers included: the actions call them across modules), so every module is listed
in ``MODULES``. Validation uses ``numpydoc.validate``, the checker behind the NumPy and SciPy documentation builds.
A text check also scans every docstring in the plugin's source for Sphinx roles, which plain-text readers do not
render.

numpydoc is a test dependency of the development environment (the ``test`` extra). The test image installs pytest
only, so there the gate is skipped; it runs on every development checkout and in CI's test job.
"""

from __future__ import annotations

import ast
import enum
import importlib
import inspect
import itertools
import re
import typing
from pathlib import Path

import pytest

numpydoc_validate = pytest.importorskip("numpydoc.validate", reason="numpydoc (the test extra) is not installed.")

PACKAGE = "stochastics_plugin"
"""The package the gate documents."""

MODULES = (
    "stochastics_plugin",
    "stochastics_plugin._earlier_identifiers",
    "stochastics_plugin.actions",
    "stochastics_plugin.actions._aorc_source",
    "stochastics_plugin.actions._archive",
    "stochastics_plugin.actions._domain_selection",
    "stochastics_plugin.actions._engine",
    "stochastics_plugin.actions._chain_export",
    "stochastics_plugin.actions._chains",
    "stochastics_plugin.actions._fragility",
    "stochastics_plugin.actions._mode1",
    "stochastics_plugin.actions._mode2",
    "stochastics_plugin.actions._parametric",
    "stochastics_plugin.actions._rainfall_export",
    "stochastics_plugin.actions._peaks",
    "stochastics_plugin.actions._records",
    "stochastics_plugin.actions._secondaries",
    "stochastics_plugin.actions._single_quantile",
    "stochastics_plugin.actions._slam",
    "stochastics_plugin.actions._sst_events",
    "stochastics_plugin.actions._stac",
    "stochastics_plugin.actions._study_recipe",
    "stochastics_plugin.actions.assemble_frequency",
    "stochastics_plugin.actions.build_catalog",
    "stochastics_plugin.actions.build_domain",
    "stochastics_plugin.actions.export_event",
    "stochastics_plugin.actions.prepare",
    "stochastics_plugin.actions.resample_catalog",
    "stochastics_plugin.actions.run_study",
    "stochastics_plugin.actions.sample_events",
    "stochastics_plugin.bundle",
    "stochastics_plugin.cc_runs",
    "stochastics_plugin.checkpoint",
    "stochastics_plugin.cli",
    "stochastics_plugin.errors",
    "stochastics_plugin.exit_codes",
    "stochastics_plugin.logging_setup",
    "stochastics_plugin.registry",
    "stochastics_plugin.runtime",
    "stochastics_plugin.self_check",
    "stochastics_plugin.storage",
    "stochastics_plugin.validation",
    "stochastics_plugin.versions",
    "stochastics_plugin.worker_sizing",
)
"""Every module of the plugin; each declares ``__all__``."""

ENTRY_MODULE = "stochastics_plugin.__main__"
"""``python -m stochastics_plugin``, which runs the command when imported; its docstring is read from the source."""

ENFORCED_CHECKS = frozenset({
    "GL02", "GL03", "GL05", "GL06", "GL07", "GL08", "GL09", "GL10",
    "SS01", "SS02", "SS03", "SS04", "SS05", "SS06",
    "PR01", "PR02", "PR03", "PR04", "PR05", "PR06", "PR07", "PR08", "PR09", "PR10",
    "RT01", "RT02", "RT03", "RT04", "RT05",
    "YD01",
})
"""numpydoc checks that fail the build. GL01 is excluded because the house style starts the summary on the opening
line; ES01, SA01 and EX01 are not requirements."""

SPHINX_ROLE = re.compile(r":(func|class|meth|mod|attr|obj|data|exc|ref):")
"""Sphinx cross-reference roles, which plain-text readers do not render."""


def _is_public_member(member: object) -> bool:
    """Return True for a function, classmethod, staticmethod or property with a getter."""
    if inspect.isfunction(member) or isinstance(member, (classmethod, staticmethod)):
        return True
    return isinstance(member, property) and member.fget is not None


def _own(obj: object) -> bool:
    """Return True for an object the plugin defines; re-exported Stochastics or SDK objects are documented there."""
    return str(getattr(obj, "__module__", "")).split(".")[0] == PACKAGE


def _public_object_names() -> list[str]:
    """Return the importable qualified names of every public function, class and class member."""
    names: set[str] = set()
    for module_name in MODULES:
        module = importlib.import_module(module_name)
        for name in getattr(module, "__all__", ()):
            obj = getattr(module, name)
            if not (inspect.isfunction(obj) or inspect.isclass(obj)) or not _own(obj):
                continue
            qualified = f"{obj.__module__}.{obj.__qualname__}"
            names.add(qualified)
            if inspect.isclass(obj):
                for member_name, member in vars(obj).items():
                    if not member_name.startswith("_") and _is_public_member(member):
                        names.add(f"{qualified}.{member_name}")
    return sorted(names)


CONSTRUCTOR_CHECKS = frozenset({"PR01", "PR02"})
"""The parameter checks numpydoc applies to a class through its constructor. A ``typing.Protocol`` is never
constructed and an ``enum.Enum`` is constructed by value lookup only, so for those classes the generic
``*args``/``**kwargs`` or ``*values`` signature numpydoc reads is not a parameter list to document."""


def _unconstructed(qualified_name: str) -> bool:
    """Return True for a Protocol or Enum class, whose generic constructor signature is not documented."""
    module_name, _, name = qualified_name.rpartition(".")
    try:
        obj = getattr(importlib.import_module(module_name), name)
    except (ImportError, AttributeError):
        return False
    return inspect.isclass(obj) and (issubclass(obj, enum.Enum) or bool(getattr(obj, "_is_protocol", False))
                                     and typing.Protocol in obj.__mro__)


def _enforced_errors(qualified_name: str) -> list[str]:
    """Return formatted enforced numpydoc errors for one object."""
    result = numpydoc_validate.validate(qualified_name)
    skipped = CONSTRUCTOR_CHECKS if _unconstructed(qualified_name) else frozenset()
    return [f"{code}: {message}" for code, message in result["errors"] if code in ENFORCED_CHECKS - skipped]


def _joined(prefix: str, name: str) -> str:
    """Return a dotted name extended by one more part."""
    return f"{prefix}.{name}" if prefix else name


def _collect_docstrings(node: ast.AST, prefix: str, label: str, found: list[tuple[str, str]]) -> None:
    """Append ``(location, text)`` for the docstrings in a syntax-tree node and everything under it."""
    if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        text = ast.get_docstring(node, clean=False)
        if text:
            found.append((f"{label}:{prefix or '<module>'}", text))
    for field in ("body", "orelse", "finalbody"):
        statements = getattr(node, field, None)
        if not isinstance(statements, list):
            continue
        for before, after in itertools.pairwise(statements):
            if (isinstance(before, (ast.Assign, ast.AnnAssign)) and isinstance(after, ast.Expr)
                    and isinstance(after.value, ast.Constant) and isinstance(after.value.value, str)):
                target = before.targets[0] if isinstance(before, ast.Assign) else before.target
                found.append((f"{label}:{_joined(prefix, ast.unparse(target))}", after.value.value))
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            _collect_docstrings(child, _joined(prefix, child.name), label, found)
        else:
            _collect_docstrings(child, prefix, label, found)


def _source_docstrings(module_name: str) -> list[tuple[str, str]]:
    """Return ``(location, text)`` for every docstring in one module's source file."""
    path = Path(inspect.getfile(importlib.import_module(module_name))).resolve()
    found: list[tuple[str, str]] = []
    _collect_docstrings(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)), "", module_name, found)
    return found


def test_every_module_is_listed() -> None:
    """``MODULES`` names every module of the package, so a new module cannot escape the gate."""
    root = Path(inspect.getfile(importlib.import_module(PACKAGE))).resolve().parent
    found = {PACKAGE + "".join(f".{part}" for part in path.relative_to(root).with_suffix("").parts)
             for path in root.rglob("*.py")}
    found = {name.removesuffix(".__init__") for name in found}
    assert found == {*MODULES, ENTRY_MODULE}


def test_entry_module_has_docstring() -> None:
    """The ``python -m`` entry module explains itself (read from source: importing it runs the command)."""
    root = Path(inspect.getfile(importlib.import_module(PACKAGE))).resolve().parent
    assert ast.get_docstring(ast.parse((root / "__main__.py").read_text(encoding="utf-8")))


@pytest.mark.parametrize("qualified_name", _public_object_names())
def test_public_docstring_is_complete(qualified_name: str) -> None:
    """Every public object passes the enforced numpydoc checks."""
    problems = _enforced_errors(qualified_name)
    assert not problems, f"{qualified_name}:\n  " + "\n  ".join(problems)


@pytest.mark.parametrize("module_name", MODULES)
def test_module_has_docstring_and_all(module_name: str) -> None:
    """Every module explains its purpose and declares its public names."""
    module = importlib.import_module(module_name)
    assert module.__doc__ and module.__doc__.strip(), f"{module_name} has no module docstring."
    assert isinstance(getattr(module, "__all__", None), list), f"{module_name} declares no __all__ list."


@pytest.mark.parametrize("module_name", MODULES)
def test_public_names_are_listed(module_name: str) -> None:
    """Every function and class a module defines without a leading underscore is in its ``__all__``."""
    module = importlib.import_module(module_name)
    unlisted = [name for name, obj in vars(module).items()
                if not name.startswith("_") and name not in module.__all__
                and (inspect.isfunction(obj) or inspect.isclass(obj)) and obj.__module__ == module_name]
    assert not unlisted, f"{module_name} defines public names missing from __all__: {unlisted}"


@pytest.mark.parametrize("module_name", MODULES)
def test_docstrings_use_no_sphinx_roles(module_name: str) -> None:
    """Docstrings use plain double-backtick literals, not Sphinx roles."""
    problems = [f"{location}: {match.group(0)!r}"
                for location, text in _source_docstrings(module_name)
                for match in SPHINX_ROLE.finditer(text)]
    assert not problems, "Sphinx roles in docstrings:\n  " + "\n  ".join(problems)
