"""The exit-code registry and the one mapping from exceptions to exit codes.

The codes are the cloud-compute registry (cc-standards STD-PLG-011):

====  ==========================  =================  ==================================================
Code  Class                       Retryable          Meaning
====  ==========================  =================  ==================================================
0     success                     no                 every declared output written and verified
1     internal error              no                 an unexpected exception
2     usage or configuration      no                 malformed payload, missing attribute, unsupported request
3     input error                 no                 declared input absent, unreadable or invalid
4     transient dependency        yes                store or network timeout, throttle, termination signal
5     resource exhaustion         yes, after resize  memory, disk, or a time limit inside the plugin
6     numerical failure           no                 divergence, non-convergence, invalid result domain
7     licence or entitlement      no                 a wrapped component refused to run
====  ==========================  =================  ==================================================

``classify`` decides the code of any exception in a fixed order, so the same exception always ends the process
with the same code: the plugin's own classes first (``stochastics_plugin.errors``), then memory and
disk exhaustion, then object-store failures (botocore, urllib3), then .NET exceptions that reached Python
untranslated (pythonnet types from the ``System`` namespace), then the Stochastics engine's named failures, then
HTTP and socket failures (``urllib.error``, ``http.client``, ``ConnectionError``, ``TimeoutError``), then
numerical errors, then ``NotImplementedError``, and finally everything else as an internal error. Classes
are matched by module and qualified name along the exception's method resolution order, so the mapping needs no
optional import (botocore, pythonnet, Stochastics) to classify a failure.
"""

from __future__ import annotations

import errno
from dataclasses import dataclass
from enum import IntEnum

from stochastics_plugin.errors import PluginError

__all__ = ["ExitClassification", "ExitCode", "classify", "describe"]


class ExitCode(IntEnum):
    """The registered process exit codes."""

    SUCCESS = 0
    INTERNAL = 1
    CONFIGURATION = 2
    INPUT = 3
    TRANSIENT = 4
    RESOURCES = 5
    NUMERICAL = 6
    LICENCE = 7


RETRYABLE: frozenset[ExitCode] = frozenset({ExitCode.TRANSIENT, ExitCode.RESOURCES})
"""The codes after which the platform may retry the job (code 5 only after resizing the job)."""


@dataclass(frozen=True)
class ExitClassification:
    """The exit code of one failure and why.

    Parameters
    ----------
    code : ExitCode
        The exit code.
    failure_class : str
        The registry class name, for example ``"input error"``.
    reason : str
        The rule that decided the code, for example ``"botocore NoSuchKey"``.
    """

    code: ExitCode
    failure_class: str
    reason: str

    @property
    def retryable(self) -> bool:
        """Whether the platform may retry the job."""
        return self.code in RETRYABLE


_CLASS_NAMES = {
    ExitCode.SUCCESS: "success",
    ExitCode.INTERNAL: "internal error",
    ExitCode.CONFIGURATION: "usage or configuration error",
    ExitCode.INPUT: "input error",
    ExitCode.TRANSIENT: "transient dependency error",
    ExitCode.RESOURCES: "resource exhaustion",
    ExitCode.NUMERICAL: "numerical failure",
    ExitCode.LICENCE: "licence or entitlement error",
}


def describe(code: int) -> str:
    """Return the registry class name of an exit code.

    Parameters
    ----------
    code : int
        An exit code of the registry (0 to 7).

    Returns
    -------
    str
        The class name, for example ``"input error"``.
    """
    return _CLASS_NAMES[ExitCode(code)]


def _result(code: ExitCode, reason: str) -> ExitClassification:
    return ExitClassification(code, _CLASS_NAMES[code], reason)


def _names(error: BaseException) -> list[tuple[str, str]]:
    """Return ``(module, qualified name)`` of every class in the exception's method resolution order."""
    return [(getattr(kind, "__module__", ""), getattr(kind, "__qualname__", kind.__name__))
            for kind in type(error).__mro__]


# --- botocore and urllib3 -----------------------------------------------------------------------------------------

_BOTO_TRANSIENT = frozenset({
    "EndpointConnectionError", "ConnectionClosedError", "ReadTimeoutError", "ConnectTimeoutError",
    "ConnectionError", "HTTPClientError", "ProxyConnectionError", "ResponseStreamingError",
    "IncompleteReadError",
})
"""botocore exception classes of an unreachable, slow or interrupted endpoint."""

_BOTO_CONFIGURATION = frozenset({"NoCredentialsError", "PartialCredentialsError", "NoRegionError",
                                 "InvalidConfigError", "ProfileNotFound"})
"""botocore exception classes of missing or invalid client configuration."""

_S3_ABSENT = frozenset({"NoSuchKey", "404", "NotFound", "NoSuchBucket"})
_S3_DENIED = frozenset({"AccessDenied", "403", "InvalidAccessKeyId", "SignatureDoesNotMatch", "AllAccessDisabled"})
_S3_TRANSIENT = frozenset({"Throttling", "ThrottlingException", "SlowDown", "RequestTimeout", "RequestLimitExceeded",
                           "ServiceUnavailable", "InternalError", "500", "502", "503", "504",
                           "TooManyRequestsException"})

_URLLIB3_TRANSIENT = frozenset({"ProtocolError", "NewConnectionError", "ConnectTimeoutError", "ReadTimeoutError",
                                "MaxRetryError", "IncompleteRead"})


def _client_error(error: BaseException) -> ExitClassification:
    """Classify a botocore ``ClientError`` by its service error code and HTTP status."""
    response = getattr(error, "response", None) or {}
    details = response.get("Error", {}) if isinstance(response, dict) else {}
    code = str(details.get("Code", ""))
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(response, dict) else None
    if code in _S3_ABSENT:
        return _result(ExitCode.INPUT, f"object store reports {code}: the object is absent")
    if code in _S3_DENIED:
        return _result(ExitCode.CONFIGURATION, f"object store reports {code}: credentials or grant")
    if code in _S3_TRANSIENT or (isinstance(status, int) and status >= 500):
        return _result(ExitCode.TRANSIENT, f"object store reports {code or status}: retry")
    return _result(ExitCode.INTERNAL, f"object store reports {code or status}")


# --- .NET exceptions that reached Python untranslated ---------------------------------------------------------

_NET_RESOURCES = frozenset({"OutOfMemoryException", "InsufficientMemoryException",
                            "InsufficientExecutionStackException"})
_NET_NUMERICAL = frozenset({"ArithmeticException", "OverflowException", "DivideByZeroException",
                            "NotFiniteNumberException"})
_NET_CONFIGURATION = frozenset({"ArgumentException", "ArgumentOutOfRangeException", "ArgumentNullException",
                                "NotSupportedException", "NotImplementedException"})
_NET_INPUT = frozenset({"IOException", "FileNotFoundException", "DirectoryNotFoundException", "EndOfStreamException",
                        "InvalidDataException", "FormatException"})
_NET_TRANSIENT = frozenset({"TimeoutException", "OperationCanceledException", "TaskCanceledException"})


def _dotnet(error: BaseException) -> ExitClassification | None:
    """Classify a .NET exception raised through pythonnet (classes from the ``System`` namespaces)."""
    names = [name for module, name in _names(error) if module == "System" or module.startswith("System.")]
    if not names:
        return None
    for name in names:
        if name in _NET_RESOURCES:
            return _result(ExitCode.RESOURCES, f".NET {name}")
        if name in _NET_NUMERICAL:
            return _result(ExitCode.NUMERICAL, f".NET {name}")
        if name in _NET_CONFIGURATION:
            return _result(ExitCode.CONFIGURATION, f".NET {name}")
        if name in _NET_INPUT:
            return _result(ExitCode.INPUT, f".NET {name}")
        if name in _NET_TRANSIENT:
            return _result(ExitCode.TRANSIENT, f".NET {name}")
    return _result(ExitCode.INTERNAL, f".NET {names[0]}")


# --- the Stochastics engine's named failures ------------------------------------------------------------------

_ENGINE = {
    # A catalog blob, recipe or prepared cache that fails its own integrity checks is an invalid input.
    ("stochastics.catalog.blob", "BlobIntegrityError"): (ExitCode.INPUT, "catalog blob integrity"),
    ("stochastics.gridded.stamps", "MissingChunkError"): (ExitCode.INPUT, "archive chunk missing from the cache"),
    ("stochastics.gridded.products", "ProductIdentityError"): (ExitCode.INPUT, "scan product identity"),
    # Refusals of a configuration the engine does not accept.
    # ``stochastics.recipe.RecipeValidationError`` is this class.
    ("stochastics.recipe._columns", "TableError"): (ExitCode.CONFIGURATION, "recipe refusal"),
    ("stochastics.knowledge.sources", "KnowledgeError"): (ExitCode.CONFIGURATION, "knowledge-uncertainty refusal"),
    ("stochastics.frequency.atlas14", "Atlas14CoverageError"): (ExitCode.CONFIGURATION, "outside Atlas 14 coverage"),
    # A frequency curve's quantile at a sampled probability that is not finite and nonnegative (a ValueError).
    ("stochastics._magnitude_errors", "UnrepresentableQuantileError"): (ExitCode.NUMERICAL,
                                                                        "quantile not representable"),
    # Remote data that could not be reached.
    ("stochastics.frequency.atlas14", "Atlas14UnavailableError"): (ExitCode.TRANSIENT, "Atlas 14 service unavailable"),
    ("stochastics._https", "InsecureRedirectError"): (ExitCode.CONFIGURATION, "insecure redirect refused"),
    # A coordinate reference system pyproj cannot build (polygon_coordinate_reference_system, a grid's CRS).
    ("pyproj.exceptions", "CRSError"): (ExitCode.CONFIGURATION, "coordinate reference system refused"),
    # The Numerics runtime could not be loaded: a defect of the image, not of the request.
    ("pynumerics.runtime", "RuntimeLoadError"): (ExitCode.INTERNAL, ".NET runtime or Numerics.dll not loadable"),
}


def classify(error: BaseException) -> ExitClassification:
    """Return the exit code of an exception and the rule that decided it.

    Parameters
    ----------
    error : BaseException
        The exception that ended an action.

    Returns
    -------
    ExitClassification
        The code, its registry class and the deciding rule.
    """
    if isinstance(error, PluginError):
        return _result(ExitCode(error.exit_code), type(error).__name__)
    if isinstance(error, KeyboardInterrupt):
        return _result(ExitCode.TRANSIENT, "interrupted by a termination signal")
    if isinstance(error, MemoryError):
        return _result(ExitCode.RESOURCES, "MemoryError")
    if isinstance(error, OSError) and error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
        return _result(ExitCode.RESOURCES, "disk full")

    names = _names(error)
    modules = {module.split(".")[0] for module, _ in names}
    if "botocore" in modules:
        if any(name == "ClientError" for _, name in names):
            return _client_error(error)
        for _, name in names:
            if name in _BOTO_TRANSIENT:
                return _result(ExitCode.TRANSIENT, f"botocore {name}")
            if name in _BOTO_CONFIGURATION:
                return _result(ExitCode.CONFIGURATION, f"botocore {name}")
    if "urllib3" in modules:
        for _, name in names:
            if name in _URLLIB3_TRANSIENT:
                return _result(ExitCode.TRANSIENT, f"urllib3 {name}")

    dotnet = _dotnet(error)
    if dotnet is not None:
        return dotnet

    for module, name in names:
        decided = _ENGINE.get((module, name))
        if decided is not None:
            return _result(decided[0], decided[1])

    if any(module == "urllib.error" and name == "HTTPError" for module, name in names):
        status = getattr(error, "code", None)
        if status in (401, 403):
            return _result(ExitCode.CONFIGURATION, f"HTTP {status}: credentials or grant")
        if status in (404, 410):
            return _result(ExitCode.INPUT, f"HTTP {status}: the resource is absent")
        if isinstance(status, int) and (status == 429 or status >= 500):
            return _result(ExitCode.TRANSIENT, f"HTTP {status}: retry")
        return _result(ExitCode.INTERNAL, f"HTTP {status}")
    if any(module == "http.client" and name == "InvalidURL" for module, name in names):
        # A malformed URL (archive_base_url, a store endpoint) will never be reached by retrying.
        return _result(ExitCode.CONFIGURATION, "http.client InvalidURL: the URL is malformed")
    if any(module == "urllib.error" and name == "URLError" for module, name in names) or any(
            module == "http.client" for module, _ in names[:1]):
        return _result(ExitCode.TRANSIENT, f"{names[0][0]} {names[0][1]}: the endpoint was not reached")
    if isinstance(error, (ConnectionError, TimeoutError)):
        return _result(ExitCode.TRANSIENT, type(error).__name__)
    if any(module.startswith("numpy") and name == "LinAlgError" for module, name in names):
        return _result(ExitCode.NUMERICAL, "numpy LinAlgError")
    if isinstance(error, ArithmeticError):
        return _result(ExitCode.NUMERICAL, type(error).__name__)
    if isinstance(error, NotImplementedError):
        return _result(ExitCode.CONFIGURATION, "NotImplementedError: unsupported request")
    return _result(ExitCode.INTERNAL, type(error).__name__)
