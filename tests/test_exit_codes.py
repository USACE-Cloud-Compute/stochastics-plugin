"""The exit-code mapping, one deterministic regression per code.

Each case names an exception the plugin can meet and the code it must end the process with; ``classify`` is
pure, so every case is checked twice for determinism. The process-level cases run the command itself.
"""

from __future__ import annotations

import errno
import urllib.error

import numpy as np
import pytest
from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)
from urllib3.exceptions import ProtocolError

from stochastics_plugin import errors
from stochastics_plugin.exit_codes import ExitCode, classify, describe


def _dotnet(name: str) -> BaseException:
    """An exception whose class looks like a pythonnet .NET exception from the System namespace."""
    return type(name, (Exception,), {"__module__": "System"})("from .NET")


def _client_error(code: str, status: int = 400) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "m"}, "ResponseMetadata": {"HTTPStatusCode": status}},
                       "GetObject")


def _engine(module: str, name: str, base: type = ValueError) -> BaseException:
    """An exception with the module and name of a Stochastics engine class (no engine import needed)."""
    return type(name, (base,), {"__module__": module})("engine")


CASES: list[tuple[str, BaseException, ExitCode]] = [
    # 1 internal
    ("plain RuntimeError", RuntimeError("bug"), ExitCode.INTERNAL),
    ("plain TypeError", TypeError("bug"), ExitCode.INTERNAL),
    ("unknown .NET exception", _dotnet("InvalidCastException"), ExitCode.INTERNAL),
    ("Numerics not loadable", _engine("pynumerics.runtime", "RuntimeLoadError", RuntimeError), ExitCode.INTERNAL),
    ("PluginError base", errors.PluginError("bug"), ExitCode.INTERNAL),
    # 2 configuration
    ("ConfigurationError", errors.ConfigurationError("bad"), ExitCode.CONFIGURATION),
    ("stub", errors.UnsupportedRequestError("x", issue="HYDRO-2362", missing="m"), ExitCode.CONFIGURATION),
    ("NotImplementedError", NotImplementedError("x"), ExitCode.CONFIGURATION),
    ("recipe refusal", _engine("stochastics.recipe._columns", "TableError"), ExitCode.CONFIGURATION),
    ("knowledge refusal", _engine("stochastics.knowledge.sources", "KnowledgeError"), ExitCode.CONFIGURATION),
    ("no credentials", NoCredentialsError(), ExitCode.CONFIGURATION),
    ("access denied", _client_error("AccessDenied", 403), ExitCode.CONFIGURATION),
    (".NET ArgumentOutOfRangeException", _dotnet("ArgumentOutOfRangeException"), ExitCode.CONFIGURATION),
    ("HTTP 403", urllib.error.HTTPError("https://x", 403, "Forbidden", None, None), ExitCode.CONFIGURATION),
    # 3 input
    ("InputError", errors.InputError("absent"), ExitCode.INPUT),
    ("NoSuchKey", _client_error("NoSuchKey", 404), ExitCode.INPUT),
    ("blob integrity", _engine("stochastics.catalog.blob", "BlobIntegrityError"), ExitCode.INPUT),
    ("missing chunk", _engine("stochastics.archive.stamps", "MissingChunkError", KeyError), ExitCode.INPUT),
    (".NET FileNotFoundException", _dotnet("FileNotFoundException"), ExitCode.INPUT),
    ("HTTP 404", urllib.error.HTTPError("https://x", 404, "Not Found", None, None), ExitCode.INPUT),
    # 4 transient
    ("TransientDependencyError", errors.TransientDependencyError("x"), ExitCode.TRANSIENT),
    ("termination signal", errors.TerminationRequested("SIGTERM"), ExitCode.TRANSIENT),
    ("KeyboardInterrupt", KeyboardInterrupt(), ExitCode.TRANSIENT),
    ("endpoint unreachable", EndpointConnectionError(endpoint_url="http://minio:9000"), ExitCode.TRANSIENT),
    ("read timeout", ReadTimeoutError(endpoint_url="http://minio:9000"), ExitCode.TRANSIENT),
    ("S3 SlowDown", _client_error("SlowDown", 503), ExitCode.TRANSIENT),
    ("S3 5xx", _client_error("Whatever", 502), ExitCode.TRANSIENT),
    ("urllib3 ProtocolError", ProtocolError("reset"), ExitCode.TRANSIENT),
    ("ConnectionResetError", ConnectionResetError(), ExitCode.TRANSIENT),
    ("TimeoutError", TimeoutError(), ExitCode.TRANSIENT),
    ("URLError", urllib.error.URLError("unreachable"), ExitCode.TRANSIENT),
    ("HTTP 503", urllib.error.HTTPError("https://x", 503, "Unavailable", None, None), ExitCode.TRANSIENT),
    ("Atlas 14 unavailable", _engine("stochastics.frequency.atlas14", "Atlas14UnavailableError", OSError),
     ExitCode.TRANSIENT),
    (".NET TimeoutException", _dotnet("TimeoutException"), ExitCode.TRANSIENT),
    # 5 resources
    ("MemoryError", MemoryError(), ExitCode.RESOURCES),
    ("disk full", OSError(errno.ENOSPC, "No space left on device"), ExitCode.RESOURCES),
    ("ResourceExhaustedError", errors.ResourceExhaustedError("x"), ExitCode.RESOURCES),
    ("ActionTimeoutError", errors.ActionTimeoutError("x"), ExitCode.RESOURCES),
    (".NET OutOfMemoryException", _dotnet("OutOfMemoryException"), ExitCode.RESOURCES),
    # 6 numerical
    ("NumericalError", errors.NumericalError("diverged"), ExitCode.NUMERICAL),
    ("ZeroDivisionError", ZeroDivisionError(), ExitCode.NUMERICAL),
    ("OverflowError", OverflowError(), ExitCode.NUMERICAL),
    ("FloatingPointError", FloatingPointError(), ExitCode.NUMERICAL),
    ("ArithmeticError (Numerics translation)", ArithmeticError("Numerics"), ExitCode.NUMERICAL),
    ("numpy LinAlgError", np.linalg.LinAlgError("singular"), ExitCode.NUMERICAL),
    (".NET OverflowException", _dotnet("OverflowException"), ExitCode.NUMERICAL),
    # 7 licence
    ("LicenceError", errors.LicenceError("refused"), ExitCode.LICENCE),
]


@pytest.mark.parametrize(("label", "error", "expected"), CASES, ids=[c[0] for c in CASES])
def test_every_failure_maps_to_its_registered_code(label: str, error: BaseException, expected: ExitCode) -> None:
    first, second = classify(error), classify(error)
    assert first == second
    assert first.code == expected, f"{label}: {first}"
    assert first.failure_class == describe(expected)


def test_every_registered_code_has_a_case() -> None:
    covered = {expected for _, _, expected in CASES}
    assert covered == set(ExitCode) - {ExitCode.SUCCESS}


def test_retryable_codes_are_four_and_five() -> None:
    assert [c for c in ExitCode if classify(_for(c)).retryable] == [ExitCode.TRANSIENT, ExitCode.RESOURCES]


def _for(code: ExitCode) -> BaseException:
    return next(error for _, error, expected in CASES if expected == code) if code else RuntimeError()


def test_stub_message_names_the_issue_and_the_missing_function() -> None:
    error = errors.UnsupportedRequestError("Format x.", issue="HYDRO-2362", missing="stochastics.exports.storms_csv")
    assert isinstance(error, NotImplementedError) and error.exit_code == 2
    assert "HYDRO-2362" in str(error) and "stochastics.exports.storms_csv" in str(error)


def test_real_engine_error_classes_are_matched_by_name() -> None:
    from stochastics.catalog.blob import BlobIntegrityError
    from stochastics.knowledge.sources import KnowledgeError
    from stochastics.recipe import RecipeValidationError

    assert classify(BlobIntegrityError("bad blob")).code == ExitCode.INPUT
    assert classify(RecipeValidationError("sst-mode", "refused")).code == ExitCode.CONFIGURATION
    assert classify(KnowledgeError("ku-sources", "refused")).code == ExitCode.CONFIGURATION



@pytest.mark.parametrize(("error", "expected"), [
    (OSError(errno.ENOSPC, "No space left on device"), ExitCode.RESOURCES),
    (ConnectionResetError("reset"), ExitCode.TRANSIENT),
    (TimeoutError("timed out"), ExitCode.TRANSIENT),
    (_engine("botocore.exceptions", "ReadTimeoutError"), ExitCode.TRANSIENT),
], ids=["disk full", "connection reset", "timeout", "botocore timeout"])
def test_reading_input_keeps_retryable_failures(error: BaseException, expected: ExitCode) -> None:
    from stochastics_plugin.runtime import reading_input

    with pytest.raises(type(error)) as caught:
        with reading_input("aorc_cache"):
            raise error
    assert caught.value is error and classify(caught.value).code == expected


def test_refusals_keep_retryable_failures() -> None:
    from stochastics_plugin.runtime import refusals

    error = _engine("botocore.exceptions", "ReadTimeoutError")
    with pytest.raises(type(error)) as caught:
        with refusals("the engine call"):
            raise error
    assert classify(caught.value).code == ExitCode.TRANSIENT


def test_reading_input_still_makes_an_unreadable_input_an_input_error() -> None:
    from stochastics_plugin.runtime import reading_input

    with pytest.raises(errors.InputError):
        with reading_input("catalog"):
            raise OSError(errno.ENOENT, "No such file")


def test_a_refused_coordinate_reference_system_is_a_configuration_error() -> None:
    import pyproj

    with pytest.raises(pyproj.exceptions.CRSError) as caught:
        pyproj.CRS("not-a-crs")
    assert classify(caught.value).code == ExitCode.CONFIGURATION


def test_a_malformed_url_is_not_transient() -> None:
    import http.client

    classified = classify(http.client.InvalidURL("nonnumeric port: 'x'"))
    assert classified.code == ExitCode.CONFIGURATION and not classified.retryable
    assert classify(http.client.RemoteDisconnected("closed")).code == ExitCode.TRANSIENT


def test_refusals_turn_only_an_engine_raised_type_error_into_a_configuration_error() -> None:
    from stochastics.identity import datetime_from_ticks

    from stochastics_plugin.runtime import refusals

    # The engine refusing an argument's type with an explicit raise is a refusal of the configuration (exit 2).
    with pytest.raises(errors.ConfigurationError, match="ticks must be an integer") as refused:
        with refusals("the ticks"):
            datetime_from_ticks(True)
    assert refused.value.exit_code == 2
    # A TypeError the interpreter raises from an operation is a defect: it propagates and classifies as internal.
    with pytest.raises(TypeError) as defect:
        with refusals("the operation"):
            None + 1  # noqa: B018
    assert not isinstance(defect.value, errors.PluginError) and classify(defect.value).code == ExitCode.INTERNAL


def test_archive_command_input_failures_are_input_errors(monkeypatch) -> None:
    import stochastics.cli.archive as archive

    from stochastics_plugin.actions._archive import run_archive

    def failing(error: BaseException):
        def run(argv, out):
            raise error
        return run

    for error in (ValueError("malformed manifest"), OSError(errno.ENOENT, "No such file"), KeyError(1980)):
        monkeypatch.setattr(archive, "run_command", failing(error))
        with pytest.raises(errors.InputError) as caught:
            run_archive(["stats", "x"])
        assert caught.value.exit_code == 3
    retryable = ConnectionResetError("reset")
    monkeypatch.setattr(archive, "run_command", failing(retryable))
    with pytest.raises(ConnectionResetError):
        run_archive(["fetch", "x"])
    monkeypatch.setattr(archive, "run_command", failing(RuntimeError("engine defect")))
    with pytest.raises(RuntimeError):
        run_archive(["stats", "x"])


def test_archive_command_keeps_a_classified_failure_code(monkeypatch) -> None:
    import io
    import stochastics.cli.archive as archive

    from stochastics_plugin.actions._archive import run_archive

    def failing(error: BaseException):
        def run(argv, out):
            raise error
        return run

    denied = urllib.error.HTTPError("https://example.invalid/x", 403, "Forbidden", {}, io.BytesIO())
    coverage = _engine("stochastics.frequency.atlas14", "Atlas14CoverageError")
    for error, code in ((denied, ExitCode.CONFIGURATION), (coverage, ExitCode.CONFIGURATION)):
        monkeypatch.setattr(archive, "run_command", failing(error))
        with pytest.raises(type(error)) as caught:
            run_archive(["stats", "x"])
        assert caught.value is error and classify(caught.value).code == code
