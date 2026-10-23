"""``build-domain``: build the transposition-domain artifacts of a watershed.

``domain_method`` ``scan-geometry`` runs ``stochastics archive geometry`` (the AORC scan geometry of the domain and
watershed, written as ``<name>.geometry``) and, with ``build_sampling_map``, ``stochastics archive sampling-map``
(``<name>.shg4k``). Both read AORC probe objects from the archive (network egress to ``archive_base_url``, the
public NOAA bucket by default) into a cache inside the work directory. ``slam`` draws SLAM transposition domains
with ``stochastics.domain`` (derived from SLAM-SIGSIM and slam-plugin): ``stochastics_plugin.actions._slam``,
writing the domains as GeoJSON (format ``stochastics.domain.transposition-domain`` 1.0) and the run metadata.
A scan-geometry run whose ``transposition_domain`` is such a SLAM file builds on the domain
``transposition_domain_selection`` names (``stochastics_plugin.actions._domain_selection``; no default).
"""

from __future__ import annotations

import json
from typing import Any

from stochastics_plugin.actions import _slam
from stochastics_plugin.actions._archive import copy_tree, run_archive
from stochastics_plugin.actions._domain_selection import select_domain
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec

__all__ = ["SPEC", "precheck", "run"]


def _download_options(context: ActionContext) -> list[str]:
    a = context.attributes
    options = ["--cache-dir", str(context.work_directory / "aorc-cache"), "--workers", str(context.workers.workers)]
    if "archive_base_url" in a:
        options += ["--base-url", a["archive_base_url"]]
    options.append("--yes" if a["confirm_archive_download"] else "--budget-only")
    return options


def _given(attributes: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    """The attributes among ``names`` given with a value other than their schema default."""
    from stochastics_plugin.validation import load_schema

    declared = load_schema("build-domain")["properties"]["attributes"]["properties"]
    return [name for name in names if name in attributes
            and ("default" not in declared[name] or attributes[name] != declared[name]["default"])]


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse the attributes of the other method, and the SLAM method's inconsistent ones, before any input.

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a request the action refuses (exit 2); a stub is an ``UnsupportedRequestError``.
    """
    if attributes["domain_method"] == "slam":
        stray = _given(attributes, _slam.SCAN_ONLY + ("transposition_domain_selection",))
        if stray:
            raise ConfigurationError(f"{', '.join(stray)} belong to domain_method 'scan-geometry'.")
        _slam.precheck(attributes)
        return
    stray = _given(attributes, _slam.SLAM_ONLY + ("aorc_source",))
    if stray:
        raise ConfigurationError(f"{', '.join(stray)} belong to domain_method 'slam'.")


def run(context: ActionContext) -> None:
    """Build the scan geometry and the sampling map.

    Parameters
    ----------
    context : ActionContext
        The ``build-domain`` context: the ``watershed`` and ``transposition_domain`` inputs and the ``domain`` output.
    """
    a = context.attributes
    precheck(a)
    if a["domain_method"] == "slam":
        _slam.run(context)
        return
    wants_map = context.has_output("domain", "sampling_map")
    if a["build_sampling_map"] != wants_map:
        raise ConfigurationError("build_sampling_map and the declared output domain/sampling_map disagree: declare "
                                 "the output exactly when the sampling map is built.", data_source="domain")
    name = a["geometry_name"]
    geometry = context.work_directory / f"{name}.geometry"
    domain, selection = select_domain(context.input("transposition_domain"),
                                      a.get("transposition_domain_selection"), context.work_directory / "selection")
    if context.has_output("domain", "domain_selection"):
        if selection is None:
            raise ConfigurationError("The domain_selection output records the domain chosen from a SLAM "
                                     "transposition-domain file; this transposition_domain is a plain GeoJSON.",
                                     data_source="domain")
        context.output("domain", "domain_selection").write_text(
            json.dumps(selection, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    if selection is not None:
        context.summary["transposition_domain_selection"] = {
            key: selection[key] for key in ("identity", "domain_file", "domain_file_sha256", "source_file_sha256")}
    run_archive(["geometry", "--domain", str(domain), "--watershed", str(context.input("watershed")),
                 "--out", str(geometry), *_download_options(context)])
    if not a["confirm_archive_download"]:
        raise ConfigurationError("build-domain needs the AORC probe download: set confirm_archive_download to "
                                 "true to accept the budget logged above.")
    copy_tree(geometry, context.output("domain", "geometry"))
    if wants_map:
        sampling_map = context.work_directory / f"{name}.shg4k"
        run_archive(["sampling-map", "--geometry", str(geometry), "--domain", str(domain),
                     "--duration", str(a["storm_duration_hours"]), "--out", str(sampling_map),
                     "--cache-dir", str(context.work_directory / "aorc-cache")])
        copy_tree(sampling_map, context.output("domain", "sampling_map"))
    context.summary.update({"geometry": f"{name}.geometry", "sampling_map": f"{name}.shg4k" if wants_map else None})


SPEC = ActionSpec("build-domain", "Build the transposition-domain scan geometry and sampling map.", run, precheck)
