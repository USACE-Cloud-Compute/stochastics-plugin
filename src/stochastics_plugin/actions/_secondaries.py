"""Secondary inflow sources on the volume-frequency and rainfall-frequency recipes (``secondaries``).

A payload of either frequency family may declare secondary sources; their decisions join the primary recipe
through ``stochastics.recipe.secondaries.add_secondaries`` (``docs/design/secondaries-input-contract.md``):

- ``copula-linked`` (volume-frequency recipes only, whole run): ``CopulaLinkedSecondary`` with the copula
  ``{family, theta, degrees_of_freedom}`` (``rmc_numerics.copulas``), the secondary's marginal
  ``{type, parameters}`` (``rmc_numerics.distributions.create_distribution``), its critical duration and basis, and
  its own hydrograph patterns: the entry of its token in the ``secondary_patterns`` document (a JSON object of token
  to a ``stochastics-plugin.hydrograph-patterns`` 1.0 document), prepared on the recipe's grid at the
  secondary's own critical duration, as the engine prepares it;
- ``seasonal-block`` and ``seasonal-knn``: ``SeasonalSecondary`` over the ``secondary_record`` table (``record``:
  the table spec of ``stochastics_plugin.actions._records`` and the chain record's ``features``,
  ``feature_weights`` and ``chain_series``), with ``block_steps``, ``neighbour_count``, ``month_tolerance`` and
  ``variant_block_steps``. One record serves every seasonal secondary of the payload, as the default mode's one
  shared chain needs (each model gathers its own series by the shared indices);
- ``secondary_mode``: ``default`` (one shared seasonal chain, the Stochastics default) or ``engine-parity`` (the
  Hydrologics drivers' draws, whole run only).

Every computation is a Stochastics call; this module reads the declarations and routes them.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from stochastics_plugin.actions import _records
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["COPULA_FAMILIES", "OPTIONS", "SECONDARY_ATTRIBUTES", "SECONDARY_INPUTS", "apply", "precheck"]

OPTIONS = ("copula-linked", "seasonal-block", "seasonal-knn")
"""The declared secondary options."""

SECONDARY_ATTRIBUTES = ("secondaries", "secondary_mode")
"""The secondary attributes, taken by the volume-frequency and rainfall-frequency families."""

SECONDARY_INPUTS = ("secondary_patterns", "secondary_record")
"""The secondary inputs."""

COPULA_FAMILIES = {"Normal": "NormalCopula", "StudentT": "StudentTCopula", "Clayton": "ClaytonCopula",
                   "Gumbel": "GumbelCopula", "Frank": "FrankCopula", "Joe": "JoeCopula", "AMH": "AMHCopula"}
"""The copula families of ``rmc_numerics.copulas`` a copula-linked secondary takes, by family name."""

_KEYS = {
    "copula-linked": {"option", "token", "copula", "marginal", "critical_duration_hours", "basis"},
    "seasonal-block": {"option", "token", "record", "block_steps", "month_tolerance", "variant_block_steps"},
    "seasonal-knn": {"option", "token", "record", "neighbour_count", "month_tolerance", "variant_block_steps"},
}
"""The keys each option takes."""


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse malformed secondary declarations before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For ``secondary_mode`` without ``secondaries``, an unknown option or key, a repeated token, a
        copula-linked secondary outside a whole volume-frequency run, or ``engine-parity`` under ``seeds-json``.
    """
    declarations = attributes.get("secondaries")
    if declarations is None:
        if "secondary_mode" in attributes and attributes["secondary_mode"] != "default":
            raise ConfigurationError("secondary_mode applies to the declared secondaries; give secondaries.")
        return
    if not isinstance(declarations, list) or not declarations:
        raise ConfigurationError("secondaries must be a non-empty list of declarations.")
    tokens = []
    for number, declaration in enumerate(declarations):
        label = f"secondaries[{number}]"
        if not isinstance(declaration, dict) or declaration.get("option") not in OPTIONS:
            raise ConfigurationError(f"{label} must be an object whose option is one of {', '.join(OPTIONS)}.")
        stray = sorted(set(declaration) - _KEYS[declaration["option"]])
        if stray:
            raise ConfigurationError(f"{label} ({declaration['option']}) does not take {', '.join(stray)}.")
        if "token" not in declaration:
            raise ConfigurationError(f"{label} needs the secondary element's content token.")
        tokens.append(declaration["token"])
        if declaration["option"] == "copula-linked":
            if attributes["recipe_design_family"] != "volume-frequency":
                raise ConfigurationError(f"{label}: a copula-linked secondary conditions on the flow-based primary "
                                         "event of a volume-frequency recipe.")
            missing = [k for k in ("copula", "marginal", "critical_duration_hours") if k not in declaration]
            if missing:
                raise ConfigurationError(f"{label} needs {', '.join(missing)}.")
            family = declaration["copula"].get("family") if isinstance(declaration["copula"], dict) else None
            if family not in COPULA_FAMILIES:
                raise ConfigurationError(f"{label}.copula.family must be one of {', '.join(COPULA_FAMILIES)}.")
        elif not isinstance(declaration.get("record"), dict):
            raise ConfigurationError(f"{label} needs record, the table spec of the secondary_record input.")
    if len(set(tokens)) != len(tokens):
        raise ConfigurationError("secondaries must name each token once.")
    if attributes["secondary_mode"] == "engine-parity" and attributes["seed_source"] == "seeds-json":
        raise ConfigurationError("secondary_mode 'engine-parity' draws the Hydrologics drivers' streams of a whole "
                                 "run; a cloud-compute event draws the default mode's.")


def _copula(spec: dict[str, Any]) -> Any:
    """The ``rmc_numerics.copulas`` copula of ``{family, theta | rho, degrees_of_freedom}``."""
    from rmc_numerics import copulas

    family = spec["family"]
    cls = getattr(copulas, COPULA_FAMILIES[family])
    stray = sorted(set(spec) - {"family", "theta", "degrees_of_freedom"})
    if stray:
        raise ValueError(f"the copula takes family, theta and (StudentT) degrees_of_freedom; got {', '.join(stray)}.")
    if family == "StudentT":
        return cls(float(spec["theta"]), float(spec["degrees_of_freedom"]))
    return cls(float(spec["theta"]))


def _marginal(spec: dict[str, Any]) -> Any:
    """The marginal ``{type, parameters}`` (``rmc_numerics.distributions.create_distribution``)."""
    from rmc_numerics.distributions import create_distribution

    if not isinstance(spec, dict) or set(spec) != {"type", "parameters"}:
        raise ValueError("the marginal must be {type, parameters}.")
    return create_distribution(str(spec["type"]), [float(p) for p in spec["parameters"]])


def _secondary_patterns(context: ActionContext, token: str, grid: Any, critical_duration_hours: float) -> Any:
    """The pattern summaries of one copula-linked secondary: its entry of the ``secondary_patterns`` document.

    The entry is prepared on the primary's grid at the secondary's own critical duration, as the engine prepares a
    copula-linked secondary's patterns: ``peak_value`` is the peak-window mean flow over that duration, the
    quantity the secondary's target is divided by.
    """
    path = context.optional_input("secondary_patterns")
    if path is None:
        raise ConfigurationError("A copula-linked secondary scales its own hydrographs: give secondary_patterns.",
                                 data_source="secondary_patterns")
    with reading_input("secondary_patterns"):
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict) or token not in document:
            raise ValueError(f"the document holds no hydrograph patterns for token {token!r}.")
    with refusals(f"secondary {token}: critical_duration_hours"):
        own = replace(grid, critical_duration_hours=float(critical_duration_hours))
    return _records.prepare_document(document[token], "secondary_patterns", own, token).summary


def _record(context: ActionContext, spec: dict[str, Any]) -> Any:
    """The chain record of a seasonal secondary: the ``secondary_record`` table read with its spec."""
    path = context.optional_input("secondary_record")
    if path is None:
        raise ConfigurationError("A seasonal secondary resamples a record: give secondary_record.",
                                 data_source="secondary_record")
    record = _records.read_record(path, spec, "secondary_record")
    return _records.chain_record(record, spec, "secondary_record")


def _declarations(context: ActionContext, grid: Any) -> list[Any]:
    """Build the ``CopulaLinkedSecondary`` and ``SeasonalSecondary`` declarations."""
    from stochastics.recipe.secondaries import CopulaLinkedSecondary, SeasonalSecondary

    built = []
    for number, declaration in enumerate(context.attributes["secondaries"]):
        option, token = declaration["option"], str(declaration["token"])
        with refusals(f"secondaries[{number}]"):
            if option == "copula-linked":
                copula, marginal = _copula(declaration["copula"]), _marginal(declaration["marginal"])
            else:
                copula = marginal = None
        if option == "copula-linked":
            patterns = _secondary_patterns(context, token, grid, float(declaration["critical_duration_hours"]))
            with refusals(f"secondaries[{number}]"):
                built.append(CopulaLinkedSecondary(
                    token=token, copula=copula, marginal=marginal, patterns=patterns,
                    critical_duration_hours=float(declaration["critical_duration_hours"]),
                    basis=declaration.get("basis", "average_flow")))
            continue
        record = _record(context, declaration["record"])
        options = {key: int(declaration[key]) for key in ("block_steps", "neighbour_count", "month_tolerance",
                                                          "variant_block_steps") if key in declaration}
        with refusals(f"secondaries[{number}]"):
            built.append(SeasonalSecondary(token=token, method=option.removeprefix("seasonal-"), record=record,
                                           **options))
    return built


def apply(context: ActionContext, recipe: Any) -> Any:
    """Return the primary recipe with its declared secondaries' decisions (``add_secondaries``), or unchanged.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: ``secondaries``, ``secondary_mode`` and the secondary inputs.
    recipe : stochastics.recipe.model.Recipe
        The primary recipe (volume-frequency or rainfall-frequency).

    Returns
    -------
    stochastics.recipe.model.Recipe
        The recipe with the secondary columns, chains, streams and configuration.

    Raises
    ------
    ConfigurationError
        For secondary inputs without declarations, or a declaration or combination the engine refuses (exit 2).
    InputError
        For an unreadable secondary input (exit 3).
    """
    from stochastics.recipe.secondaries import add_secondaries

    a = context.attributes
    if "secondaries" not in a:
        declared = [name for name in SECONDARY_INPUTS if name in context.inputs]
        if declared:
            raise ConfigurationError(f"Inputs {', '.join(declared)} belong to the declared secondaries; give "
                                     "secondaries.", data_source=declared[0])
        return recipe
    declarations = _declarations(context, recipe.manifest.grid)
    with refusals("the secondary decisions"):
        joined = add_secondaries(recipe, declarations, mode=a["secondary_mode"])
    context.summary["secondaries"] = {"mode": a["secondary_mode"],
                                      "tokens": [d.token for d in declarations],
                                      "streams": list(joined.manifest.configuration["secondaries"]["streams"])}
    return joined
