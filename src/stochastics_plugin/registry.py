"""The action registry: action name to ``ActionSpec``, in pipeline order.

The plugin dispatches the payload's actions itself (``stochastics_plugin.cli.run_payload``) rather than through
the SDK's ``PluginManager.run_actions``, which neither validates nor maps failures to exit codes.
"""

from __future__ import annotations

from stochastics_plugin.actions import (
    assemble_frequency,
    build_catalog,
    build_domain,
    export_event,
    prepare,
    resample_catalog,
    run_study,
    sample_events,
)
from stochastics_plugin.runtime import ActionSpec

__all__ = ["ACTIONS", "action_name", "get"]

ACTIONS: dict[str, ActionSpec] = {spec.name: spec for spec in (
    build_domain.SPEC, build_catalog.SPEC, prepare.SPEC, sample_events.SPEC, export_event.SPEC,
    resample_catalog.SPEC, assemble_frequency.SPEC, run_study.SPEC)}
"""Every action: the pipeline in order, then ``run-study`` (appended; it runs first, writing the bundle that
``prepare`` and ``sample-events`` read)."""


def action_name(action: object) -> str | None:
    """Return the registered action an SDK ``Action`` names, or None.

    The action's ``type`` is read first: cc-py-sdk 05aa719 overwrites ``Action.name`` with a data source name
    while it substitutes templates in an action that declares its own inputs or outputs
    (``PluginManager._substituteActionTemplates``), so ``type`` is the reliable field; ``name`` is the fallback.

    Parameters
    ----------
    action : cc.plugin_manager.Action
        The SDK action.

    Returns
    -------
    str or None
        The registered action name, or None when neither field names one.
    """
    for field in ("type", "name"):
        value = getattr(action, field, None)
        if isinstance(value, str) and value in ACTIONS:
            return value
    return None


def get(name: str) -> ActionSpec:
    """Return a registered action.

    Parameters
    ----------
    name : str
        The action name.

    Returns
    -------
    ActionSpec
        The action's specification.

    Raises
    ------
    KeyError
        If no action of that name is registered.
    """
    return ACTIONS[name]
