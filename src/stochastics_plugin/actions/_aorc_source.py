"""Where the AORC archive is read from: the anonymous NOAA bucket, or a signed (credentialed) mirror.

``aorc_source`` ``noaa-anonymous`` (the default) reads the public bucket, or the anonymous root ``archive_base_url``
names, through ``stochastics gridded fetch`` and ``HttpObjectSource``. ``signed-mirror`` reads a credentialed
bucket through ``stochastics.gridded.s3.S3ObjectSource``, which signs every request. Its credentials come from one
of two places only, never from a payload attribute:

1. the cloud-compute ``AORC`` credentials profile, which reaches the container as ``AORC_AWS_ACCESS_KEY_ID``,
   ``AORC_AWS_SECRET_ACCESS_KEY`` (optionally ``AORC_AWS_SESSION_TOKEN``), or stormhub's ``AORC_S3_KEY`` and
   ``AORC_S3_SECRET``: ``S3ObjectSource.from_environment`` reads them with the bucket, prefix, region, endpoint,
   path-style and ``AORC_S3_ALLOW_HTTP`` variables;
2. without those keys, the job role: a credential function over boto3's default chain (instance profile, the
   container role of a Batch or ECS task, web identity), consulted on every signed attempt, so renewed temporary
   credentials are picked up. The mirror's location comes from the same variables as in 1.

The source is a transport: the cache records each object's bytes and SHA-256, and the manifest's ``source`` is the
canonical NOAA store either way, so a mirror run fills a byte-identical cache. ``aorc_source`` is therefore left out
of the run identity (``stochastics_plugin.checkpoint.NON_IDENTITY_ATTRIBUTES``): the anonymous and the signed route
of the same request have the same run key and the same checkpoint. Credentials never enter a log record, a summary
or an identity: the engine's source redacts its ``repr`` and errors, and only ``source_identity`` (bucket, prefix,
endpoint, region) is reported.
"""

from __future__ import annotations

import logging
import urllib.parse
from collections.abc import Mapping
from typing import Any

from stochastics_plugin.errors import ConfigurationError

__all__ = ["ANONYMOUS", "SIGNED_MIRROR", "aorc_object_source", "precheck_source", "signed_mirror"]

log = logging.getLogger("stochastics_plugin.aorc_source")

ANONYMOUS = "noaa-anonymous"
"""``aorc_source``: the public NOAA bucket (or the anonymous root ``archive_base_url`` names)."""

SIGNED_MIRROR = "signed-mirror"
"""``aorc_source``: a credentialed mirror read with signed requests."""

_PROFILE_KEYS = ("AORC_S3_KEY", "AORC_AWS_ACCESS_KEY_ID")
_TRUE = frozenset({"1", "true", "yes"})
_FALSE = frozenset({"0", "false", "no"})


def precheck_source(attributes: Mapping[str, Any]) -> None:
    """Refuse ``archive_base_url`` with the signed mirror: the mirror's location comes from the environment.

    Parameters
    ----------
    attributes : dict
        The validated attributes.

    Raises
    ------
    ConfigurationError
        If ``aorc_source`` is ``signed-mirror`` and ``archive_base_url`` is given.
    """
    if attributes.get("aorc_source", ANONYMOUS) == SIGNED_MIRROR and "archive_base_url" in attributes:
        raise ConfigurationError("archive_base_url names an anonymous root; with aorc_source 'signed-mirror' the "
                                 "AORC credentials profile (AORC_AWS_S3_BUCKET or AORC_S3_BASE_URL) names the mirror.")


def _flag(environment: Mapping[str, str], name: str) -> bool | None:
    text = environment.get(name, "").strip().lower()
    if not text:
        return None
    if text not in _TRUE | _FALSE:
        raise ConfigurationError(f"{name} must be true or false.")
    return text in _TRUE


def _location(environment: Mapping[str, str]) -> dict[str, Any]:
    """The mirror's bucket, prefix, region, endpoint and addressing from the profile's variables.

    The variables and their precedence are those of ``S3ObjectSource.from_environment``, which reads them together
    with static keys; the job-role route has no static keys, so the plugin reads the location itself.
    """

    def first(*names: str) -> str:
        return next((environment[name] for name in names if environment.get(name)), "")

    base_url = first("AORC_S3_BASE_URL")
    if base_url:
        parts = urllib.parse.urlsplit(base_url)
        if parts.scheme != "s3" or not parts.netloc or parts.query or parts.fragment:
            raise ConfigurationError("AORC_S3_BASE_URL must be s3://<bucket> or s3://<bucket>/<prefix>.")
        bucket, prefix = parts.netloc, parts.path.strip("/")
    else:
        bucket = first("AORC_AWS_S3_BUCKET").strip("/")
        if not bucket:
            raise ConfigurationError("aorc_source 'signed-mirror' needs the mirror bucket: set AORC_AWS_S3_BUCKET "
                                     "(the AORC credentials profile) or AORC_S3_BASE_URL.")
        prefix = first("AORC_S3_PREFIX").strip("/")
    settings: dict[str, Any] = {"prefix": prefix,
                                "region": first("AORC_S3_REGION", "AORC_AWS_DEFAULT_REGION") or "us-east-1",
                                "endpoint_url": first("AORC_S3_ENDPOINT", "AORC_AWS_ENDPOINT") or None}
    for name, setting in (("AORC_S3_PATH_STYLE", "path_style"), ("AORC_S3_ALLOW_HTTP", "allow_http")):
        value = _flag(environment, name)
        if value is not None:
            settings[setting] = value
    return {"bucket": bucket, **settings}


def _job_role_credentials() -> Any:
    """A credential function over boto3's default chain, or a configuration error when the chain finds none."""
    try:
        import boto3
        from stochastics.gridded.s3 import S3Credentials
    except ImportError as error:  # pragma: no cover - boto3 ships with cc-py-sdk
        raise ConfigurationError(f"The job-role route of aorc_source 'signed-mirror' needs boto3: {error}") from None
    found = boto3.session.Session().get_credentials()
    if found is None:
        raise ConfigurationError("aorc_source 'signed-mirror' found no credentials: declare the AORC credentials "
                                 "profile (AORC_AWS_ACCESS_KEY_ID and AORC_AWS_SECRET_ACCESS_KEY) or run with a "
                                 "job role boto3 can read.")

    def credentials() -> Any:
        frozen = found.get_frozen_credentials()
        return S3Credentials(frozen.access_key, frozen.secret_key, frozen.token or "")

    return credentials


def signed_mirror(environment: Mapping[str, str], **settings: Any) -> Any:
    """Return the ``S3ObjectSource`` of the signed mirror the environment describes.

    Parameters
    ----------
    environment : mapping
        The process environment (``ActionContext.environment``).
    **settings
        Further ``S3ObjectSource`` settings (retries, timeouts).

    Returns
    -------
    stochastics.gridded.s3.S3ObjectSource
        The mirror's object source: static keys from the ``AORC`` credentials profile, or the job role's
        credentials through boto3's default chain.

    Raises
    ------
    ConfigurationError
        When the profile is incomplete or malformed (the message names the variable, never its value), or no
        credentials are found.
    """
    from stochastics.gridded.s3 import S3ObjectSource

    try:
        if any(environment.get(name) for name in _PROFILE_KEYS):
            source = S3ObjectSource.from_environment(environment, **settings)
            route = "credentials profile"
        else:
            location = _location(environment)
            bucket = location.pop("bucket")
            source = S3ObjectSource(bucket, _job_role_credentials(), **location, **settings)
            route = "job role"
    except ConfigurationError:
        raise
    except (ValueError, TypeError) as error:
        raise ConfigurationError(f"aorc_source 'signed-mirror': {error}") from None
    log.info("AORC source: signed mirror %s (%s)", source.source_identity, route)
    return source


def aorc_object_source(attributes: Mapping[str, Any], environment: Mapping[str, str]) -> Any:
    """Return the object source of an action's AORC reads: a signed mirror, or None for the anonymous route.

    None means the anonymous route: ``stochastics gridded fetch`` (``--base-url`` when ``archive_base_url`` is
    given) and ``HttpObjectSource`` for the temperature chunks.

    Parameters
    ----------
    attributes : mapping
        The validated attributes (``aorc_source``).
    environment : mapping
        The process environment.

    Returns
    -------
    stochastics.gridded.s3.S3ObjectSource or None
        The signed mirror's source, or None for the anonymous route.
    """
    if attributes.get("aorc_source", ANONYMOUS) != SIGNED_MIRROR:
        return None
    return signed_mirror(environment)
