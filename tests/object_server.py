"""A local object server for the AORC source tests: the fixture's store, anonymous at the root and signed in a bucket.

It serves the objects of the shg-storms fixture's 1980 store (the chunk cache holds every object verbatim) in two
places on one port:

- the anonymous root, as the public NOAA bucket answers: ``/1980.zarr/<key>`` and ListObjectsV2 at ``/?``;
- a credentialed bucket, path-style as an object-storage endpoint answers ``S3ObjectSource``:
  ``/<bucket>/1980.zarr/<key>`` and ListObjectsV2 at ``/<bucket>?``. Every request there must carry an AWS
  Signature Version 4 ``Authorization`` that the server recomputes from its own credentials (with the engine's
  signer); a request without one, or with a wrong one, answers 403 ``SignatureDoesNotMatch``.

A missing object answers 404 with ``NoSuchKey``, as both endpoints do. Every request is recorded with the
headers that matter, so a test can prove which route a run took and that no credential travelled elsewhere.
"""

from __future__ import annotations

import hashlib
import threading
import urllib.parse
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

STORE_YEAR = 1980
CACHE_METADATA = (".pyhydrologics-manifest.json",)
LAST_MODIFIED = "Thu, 22 Oct 2026 09:00:00 GMT"
LISTING_MODIFIED = "2026-10-22T09:00:00.000Z"


def fixture_bucket_objects(cache_root: Path, years) -> dict[str, bytes]:
    """The objects of several cached stores keyed as a bucket holds them, ``<year>.zarr/<key>``."""
    return {f"{year}.zarr/{key}": data for year in years
            for key, data in fixture_store_objects(cache_root, year).items()}


def fixture_store_objects(cache_root: Path, year: int = STORE_YEAR) -> dict[str, bytes]:
    """The store-relative objects of one cached store (the cache's own bookkeeping files excluded)."""
    store = cache_root / "aorc-v1.1-1km" / f"{year}.zarr"
    return {path.relative_to(store).as_posix(): path.read_bytes() for path in sorted(store.rglob("*"))
            if path.is_file() and path.name not in CACHE_METADATA and not path.name.endswith(".lock")}


@dataclass
class Credentials:
    """The credentials the signed bucket accepts."""

    access_key_id: str
    secret_access_key: str
    session_token: str = ""
    region: str = "us-east-1"


@dataclass
class Request:
    """One recorded request."""

    path: str
    signed: bool
    accepted: bool
    authorization: str | None
    security_token: str | None


@dataclass
class ObjectServer:
    """The server's state: the objects by bucket key, the signed bucket's name and credentials, the requests."""

    objects: dict[str, bytes]
    bucket: str
    credentials: Credentials
    requests: list[Request] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)
    url: str = ""

    @property
    def endpoint(self) -> str:
        """The endpoint root (no path)."""
        return self.url

    def signed_requests(self) -> list[Request]:
        """Requests to the signed bucket."""
        with self.lock:
            return [r for r in self.requests if r.signed]

    def anonymous_requests(self) -> list[Request]:
        """Requests to the anonymous root."""
        with self.lock:
            return [r for r in self.requests if not r.signed]


def _etag(data: bytes) -> str:
    return '"' + hashlib.md5(data, usedforsecurity=False).hexdigest() + '"'


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002 - the standard handler's signature
        """Silence per-request logging."""

    def _signature_ok(self, state: ObjectServer) -> bool:
        from stochastics.archive.s3 import _signed_headers

        given = self.headers.get("Authorization")
        stamp = self.headers.get("X-Amz-Date")
        if not given or not stamp:
            return False
        now = datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        credentials = state.credentials
        expected = _signed_headers("GET", f"http://{self.headers['Host']}{self.path}", credentials.access_key_id,
                                   credentials.secret_access_key, credentials.session_token, credentials.region, now)
        return given == expected["Authorization"]

    def do_GET(self) -> None:
        """Answer one GET request."""
        state: ObjectServer = self.server.state  # type: ignore[attr-defined]
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        bucket_root = f"/{state.bucket}"
        signed = path == bucket_root or path.startswith(bucket_root + "/")
        accepted = (not signed) or self._signature_ok(state)
        with state.lock:
            state.requests.append(Request(self.path, signed, accepted, self.headers.get("Authorization"),
                                          self.headers.get("X-Amz-Security-Token")))
        if not accepted:
            self._send(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>", "application/xml")
            return
        key = path[len(bucket_root):] if signed else path
        key = key.lstrip("/")
        if key == "":
            self._listing(state, urllib.parse.parse_qs(parsed.query))
            return
        data = state.objects.get(key)
        if data is None:
            self._send(404, b"<Error><Code>NoSuchKey</Code></Error>", "application/xml")
        else:
            self._send(200, data, "application/octet-stream", {"ETag": _etag(data), "Last-Modified": LAST_MODIFIED})

    def _listing(self, state: ObjectServer, query: dict[str, list[str]]) -> None:
        prefix = query.get("prefix", [""])[0]
        keys = sorted(key for key in state.objects if key.startswith(prefix))
        parts = ['<?xml version="1.0" encoding="UTF-8"?>',
                 '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">',
                 f"<Name>{escape(state.bucket)}</Name><Prefix>{escape(prefix)}</Prefix>",
                 f"<KeyCount>{len(keys)}</KeyCount><MaxKeys>1000</MaxKeys><IsTruncated>false</IsTruncated>"]
        for key in keys:
            data = state.objects[key]
            etag = escape(_etag(data), {'"': "&quot;"})
            parts.append(f"<Contents><Key>{escape(key)}</Key><LastModified>{LISTING_MODIFIED}</LastModified>"
                         f"<ETag>{etag}</ETag><Size>{len(data)}</Size>"
                         "<StorageClass>STANDARD</StorageClass></Contents>")
        parts.append("</ListBucketResult>")
        self._send(200, "".join(parts).encode("utf-8"), "application/xml")

    def _send(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)


@contextmanager
def serve(objects: dict[str, bytes], bucket: str, credentials: Credentials) -> Iterator[ObjectServer]:
    """Serve the store objects anonymously under ``/`` and signed under ``/<bucket>/``; yield the server state.

    Keys without a ``<year>.zarr/`` part are objects of the 1980 store; ``fixture_bucket_objects`` keys several.
    """
    keyed = {key if ".zarr/" in key else f"{STORE_YEAR}.zarr/{key}": data for key, data in objects.items()}
    state = ObjectServer(keyed, bucket, credentials)
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    server.state = state  # type: ignore[attr-defined]
    state.url = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield state
    finally:
        server.shutdown()
        server.server_close()
