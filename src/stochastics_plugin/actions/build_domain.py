"""``build-domain``: build the transposition-domain artifacts of a watershed.

``domain_method`` ``scan-geometry`` runs ``stochastics archive geometry`` (the AORC scan geometry of the domain and
watershed, written as ``<name>.geometry``) and, with ``build_sampling_map``, ``stochastics archive sampling-map``
(``<name>.shg4k``). Both read AORC probe objects from the archive (network egress to ``archive_base_url``, the
public NOAA bucket by default) into a cache inside the work directory. ``slam`` is the SLAM domain builder
(SLAM-SIGSIM vendored as a Stochastics module), which does not exist yet: the documented stub (HYDRO-2368).
"""

from __future__ import annotations

from typing import Any

from stochastics_plugin.actions._archive import copy_tree, run_archive
from stochastics_plugin.errors import ConfigurationError, UnsupportedRequestError
from stochastics_plugin.runtime import ActionContext, ActionSpec

__all__ = ["SPEC", "precheck", "run"]


def _download_options(context: ActionContext) -> list[str]:
    a = context.attributes
    options = ["--cache-dir", str(context.work_directory / "aorc-cache"), "--workers", str(context.workers.workers)]
    if "archive_base_url" in a:
        options += ["--base-url", a["archive_base_url"]]
    options.append("--yes" if a["confirm_archive_download"] else "--budget-only")
    return options


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse the SLAM domain builder before any input is fetched."""
    if attributes["domain_method"] == "slam":
        raise UnsupportedRequestError("build-domain with domain_method 'slam' runs the SLAM domain builder.",
                                      issue="HYDRO-2368", missing="stochastics.domain (vendored SLAM-SIGSIM)")


def run(context: ActionContext) -> None:
    """Build the scan geometry and the sampling map."""
    a = context.attributes
    precheck(a)
    wants_map = context.has_output("domain", "sampling_map")
    if a["build_sampling_map"] != wants_map:
        raise ConfigurationError("build_sampling_map and the declared output domain/sampling_map disagree: declare "
                                 "the output exactly when the sampling map is built.", data_source="domain")
    name = a["geometry_name"]
    geometry = context.work_directory / f"{name}.geometry"
    domain = context.input("transposition_domain")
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


SPEC = ActionSpec("build-domain", "Build the transposition-domain scan geometry and sampling map.", "HYDRO-4001", run,
                  precheck)
