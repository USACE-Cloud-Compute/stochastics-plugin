"""Structured logging through the cloud-compute SDK logger.

``configure`` lets the SDK configure the root logger (``cc.logger.initLogger``: standard output, the level from
``CC_LOGGING_LEVEL``, default ``INFO``), then makes three changes the cloud-compute standards ask for:

- every record carries the plugin and event identity as ``key=value`` fields after the message (STD-PLG-022),
  from ``LOG_CONTEXT``, which the runtime updates with the action being run;
- timestamps are UTC with an explicit ``Z`` (STD-DET-006);
- records at ``ERROR`` and above go to standard error, the rest to standard output (STD-PLG-020).

No credential, token or signed URL is ever placed in the context (STD-PLG-023).
"""

from __future__ import annotations

import logging
import os
import sys
import time
from collections.abc import Mapping

__all__ = ["LOG_CONTEXT", "ContextFilter", "configure", "logger"]

LOG_CONTEXT: dict[str, str] = {}
"""The identity fields appended to every record: plugin, version, manifest, payload, event, action."""

FORMAT = "%(levelname)s | %(asctime)s | %(name)s | %(message)s%(context)s"
"""The line format: the SDK's level, time and message, plus the logger name and the identity fields."""

DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class ContextFilter(logging.Filter):
    """Attach the identity fields of ``LOG_CONTEXT`` to every record as ``record.context``.

    Parameters
    ----------
    context : mapping
        Field name to value; empty values are left out of the record.
    """

    def __init__(self, context: Mapping[str, str]) -> None:
        super().__init__()
        self._context = context

    def filter(self, record: logging.LogRecord) -> bool:
        """Add the context text; never drop a record.

        Parameters
        ----------
        record : logging.LogRecord
            The record being emitted.

        Returns
        -------
        bool
            Always True.
        """
        fields = " ".join(f"{key}={value}" for key, value in sorted(self._context.items()) if value != "")
        record.context = f" | {fields}" if fields else ""
        return True


class _BelowError(logging.Filter):
    """Pass only records below ``ERROR`` (the standard-output handler)."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno < logging.ERROR


def _formatter() -> logging.Formatter:
    formatter = logging.Formatter(FORMAT, DATE_FORMAT)
    formatter.converter = time.gmtime
    return formatter


def configure(environment: Mapping[str, str] | None = None) -> None:
    """Configure the root logger through the SDK and attach the identity fields.

    Parameters
    ----------
    environment : mapping, optional
        The environment to read ``CC_LOGGING_LEVEL``, ``CC_MANIFEST_ID``, ``CC_PAYLOAD_ID`` and
        ``CC_EVENT_NUMBER`` from; the process environment by default.
    """
    env = os.environ if environment is None else environment
    try:
        from cc import logger as cc_logger  # the SDK's logging initialization
        cc_logger.initLogger()
    except (ImportError, KeyError):
        logging.basicConfig(stream=sys.stdout, level=env.get("CC_LOGGING_LEVEL", "INFO"))
    from stochastics_plugin import __version__

    LOG_CONTEXT.update({"plugin": "stochastics-plugin", "version": __version__,
                        "manifest": env.get("CC_MANIFEST_ID", ""), "payload": env.get("CC_PAYLOAD_ID", ""),
                        "event": env.get("CC_EVENT_NUMBER", "")})
    root = logging.getLogger()
    context = ContextFilter(LOG_CONTEXT)
    formatter = _formatter()
    has_error_handler = False
    for handler in root.handlers:
        handler.setFormatter(formatter)
        if not any(isinstance(f, ContextFilter) for f in handler.filters):
            handler.addFilter(context)
        if getattr(handler, "_stochastics_plugin_errors", False):
            has_error_handler = True
        elif isinstance(handler, logging.StreamHandler) and handler.stream is sys.stdout:
            if not any(isinstance(f, _BelowError) for f in handler.filters):
                handler.addFilter(_BelowError())
    if not has_error_handler:
        errors = logging.StreamHandler(sys.stderr)
        errors.setLevel(logging.ERROR)
        errors.setFormatter(formatter)
        errors.addFilter(context)
        errors._stochastics_plugin_errors = True  # type: ignore[attr-defined]
        root.addHandler(errors)


def logger(name: str) -> logging.Logger:
    """Return a plugin logger (``stochastics_plugin.<name>``).

    Parameters
    ----------
    name : str
        The logger's name below ``stochastics_plugin``.

    Returns
    -------
    logging.Logger
        The logger.
    """
    return logging.getLogger(f"stochastics_plugin.{name}")
