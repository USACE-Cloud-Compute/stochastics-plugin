"""The plugin's own failure classes, one per exit code of the cloud-compute registry.

Every class carries the exit code it ends the process with (``stochastics_plugin.exit_codes`` maps every other
exception). Raise the most specific class that is true: the code drives the platform's retry policy and the
downstream jobs of the DAG (cc-standards STD-PLG-010, STD-PLG-011).
"""

from __future__ import annotations

__all__ = [
    "ActionTimeoutError",
    "ConfigurationError",
    "InputError",
    "LicenceError",
    "NumericalError",
    "PluginError",
    "ResourceExhaustedError",
    "TerminationRequested",
    "TransientDependencyError",
    "UnsupportedRequestError",
]


class PluginError(Exception):
    """The base of every failure the plugin raises on purpose.

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record (STD-PLG-024).
    """

    exit_code: int = 1
    """The process exit code of this failure class."""

    def __init__(self, message: str, *, data_source: str | None = None) -> None:
        super().__init__(message)
        self.data_source = data_source


class ConfigurationError(PluginError):
    """A malformed payload, a missing or invalid attribute, or an inconsistent manifest (exit code 2).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """

    exit_code = 2


class UnsupportedRequestError(ConfigurationError, NotImplementedError):
    """A request the Stochastics engine cannot serve yet (exit code 2, configuration: unsupported request).

    The message names the missing engine function and the HYDRO issue that delivers it; ``docs/stubs.md`` lists
    every such stub.

    Parameters
    ----------
    message : str
        What was requested.
    issue : str
        The HYDRO issue that delivers the missing function, for example ``"HYDRO-2362"``.
    missing : str
        The missing engine function or module, for example ``"stochastics.exports.storms_csv"``.
    """

    exit_code = 2

    def __init__(self, message: str, *, issue: str, missing: str) -> None:
        super().__init__(f"{message} Not implemented by the engine yet: {missing} ({issue}).")
        self.issue = issue
        self.missing = missing


class InputError(PluginError):
    """A declared input that is absent, unreadable or fails validation (exit code 3).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """

    exit_code = 3


class TransientDependencyError(PluginError):
    """A store or network timeout, throttle or interruption worth retrying (exit code 4).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """

    exit_code = 4


class TerminationRequested(TransientDependencyError):
    """The platform asked the plugin to stop (SIGTERM or SIGINT); the job may be retried (exit code 4).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """


class ResourceExhaustedError(PluginError):
    """Memory or disk exhausted, or a time limit inside the plugin reached (exit code 5, retry after resizing).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """

    exit_code = 5


class ActionTimeoutError(ResourceExhaustedError):
    """An action exceeded its own time limit (exit code 5).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """


class NumericalError(PluginError):
    """A computation that diverged, failed to converge or left its valid domain (exit code 6).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """

    exit_code = 6


class LicenceError(PluginError):
    """A wrapped component refused to run for licensing or entitlement reasons (exit code 7).

    Parameters
    ----------
    message : str
        What failed, naming the action, attribute or data source involved.
    data_source : str, optional
        The data source the failure concerns, reported in the terminal log record.
    """

    exit_code = 7
