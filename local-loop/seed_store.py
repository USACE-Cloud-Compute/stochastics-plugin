"""Create the local loop's buckets and upload the six-storm and shg-storms fixtures at the keys the manifests read.

It uploads the mode2 fixture (the rainfall-frequency records) under the ``mode2-fixture`` study, and its
twelve-event ``seeds.json`` to both studies for the per-event (``cc-per-event``) loop
(``manifests/compute/local-loop-cc.compute.json``).

The slam fixture (a watershed and an eight-season chunk cache) goes under the ``slam-fixture`` study for the
SLAM build-domain job.

It also fills the signed AORC mirror bucket (``AORC_AWS_S3_BUCKET``, through the ``AORC`` profile): the shg-storms
fixture's 1980 store at ``1980.zarr/<key>``, the layout of the public NOAA bucket, which the mirror export job reads
with signed requests (``aorc_source: signed-mirror``).

Runs inside the plugin image (it carries boto3) from ``docker compose ... run --rm seed``. Development tooling
only: the plugin itself reaches stores through the cloud-compute SDK.
"""

from __future__ import annotations

import os
from pathlib import Path

import boto3

FIXTURE = Path("/fixture")
SHG_FIXTURE = Path("/fixture-shg")
MODE2_FIXTURE = Path("/fixture-mode2")
SLAM_FIXTURE = Path("/fixture-slam")
SLAM_DATA = "model-library/slam-fixture/baseline/data"
MODE2_DATA = "model-library/mode2-fixture/baseline/data/mode2"
MODE2_OUTPUT = "model-library/mode2-fixture/baseline/simulations"
SIX_STORM_OUTPUT = "model-library/six-storm-fixture/baseline/simulations"
DATA = "model-library/six-storm-fixture/baseline/data"
SHG_DATA = "model-library/shg-storms-fixture/baseline/data"
SHG_OUTPUT = "model-library/shg-storms-fixture/baseline/simulations"
OBJECTS = {
    f"{DATA}/catalog/synthetic-six-storm.pyhcatlg": "synthetic-six-storm.pyhcatlg",
    f"{DATA}/geometry/watershed.geojson": "watershed.geojson",
    f"{DATA}/geometry/transposition-domain.geojson": "transposition-domain.geojson",
}
SHG_OBJECTS = {
    f"{SHG_DATA}/catalog/shg-storms.pyhcatlg": "shg-storms.pyhcatlg",
    f"{SHG_DATA}/geometry/watershed.geojson": "watershed.geojson",
    f"{SHG_DATA}/geometry/transposition-domain.geojson": "transposition-domain.geojson",
    f"{SHG_DATA}/hms/SST.met": "hms/SST.met",
    f"{SHG_DATA}/hms/SST.control": "hms/SST.control",
}
SHG_DIRECTORIES = {
    f"{SHG_DATA}/domain/shg.geometry": "shg.geometry",
    f"{SHG_DATA}/domain/shg.shg4k": "shg.shg4k",
    f"{SHG_OUTPUT}/catalog/aorc-cache": "aorc-cache",
}
"""Directory inputs: uploaded with the index (``.files.json``) a plugin output carries. The AORC chunk cache goes
where ``build-catalog`` publishes its cache (the ``aorc_cache`` path of its ``catalog`` output), which the loop
cannot run without the AORC archive."""


def client(profile: str):
    """Return an S3 client of a cloud-compute profile (``<profile>_AWS_*``)."""
    return boto3.client("s3", endpoint_url=os.environ[f"{profile}_AWS_ENDPOINT"],
                        aws_access_key_id=os.environ[f"{profile}_AWS_ACCESS_KEY_ID"],
                        aws_secret_access_key=os.environ[f"{profile}_AWS_SECRET_ACCESS_KEY"],
                        region_name=os.environ[f"{profile}_AWS_DEFAULT_REGION"])


def ensure_bucket(s3, bucket: str) -> None:
    """Create a bucket unless it exists."""
    existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    if bucket not in existing:
        s3.create_bucket(Bucket=bucket)
        print(f"created bucket {bucket}")


MIRROR_STORE = "aorc-cache/aorc-v1.1-1km/1980.zarr"
"""The fixture store's objects inside the committed chunk cache (the cache keeps each object's bytes verbatim)."""

CACHE_BOOKKEEPING = (".pyhydrologics-manifest.json",)


def seed_mirror() -> None:
    """Upload the fixture's 1980 store into the mirror bucket as ``1980.zarr/<key>``."""
    s3 = client("AORC")
    bucket = os.environ["AORC_AWS_S3_BUCKET"]
    ensure_bucket(s3, bucket)
    store = SHG_FIXTURE / MIRROR_STORE
    count = 0
    for path in sorted(store.rglob("*")):
        if path.is_file() and path.name not in CACHE_BOOKKEEPING and not path.name.endswith(".lock"):
            s3.upload_file(str(path), bucket, f"1980.zarr/{path.relative_to(store).as_posix()}")
            count += 1
    print(f"uploaded s3://{bucket}/1980.zarr/ ({count} store objects)")


def main() -> None:
    """Create the buckets and upload the fixtures and the mirror store."""
    ensure_bucket(client("CC"), os.environ["CC_AWS_S3_BUCKET"])
    s3 = client("FFRD")
    bucket = os.environ["FFRD_AWS_S3_BUCKET"]
    ensure_bucket(s3, bucket)
    for root, objects in ((FIXTURE, OBJECTS), (SHG_FIXTURE, SHG_OBJECTS)):
        for key, name in objects.items():
            s3.upload_file(str(root / name), bucket, key)
            print(f"uploaded s3://{bucket}/{key}")
    from stochastics_plugin.checkpoint import DIRECTORY_INDEX, canonical_json, directory_index

    for prefix, name in SHG_DIRECTORIES.items():
        index = directory_index(SHG_FIXTURE / name)
        for entry in index["files"]:
            s3.upload_file(str(SHG_FIXTURE / name / entry["path"]), bucket, f"{prefix}/{entry['path']}")
        s3.put_object(Bucket=bucket, Key=f"{prefix}/{DIRECTORY_INDEX}", Body=canonical_json(index))
        print(f"uploaded s3://{bucket}/{prefix}/ ({len(index['files'])} files and {DIRECTORY_INDEX})")
    for name in ("frequency-curve.json", "patterns.stochastics-patterns"):
        s3.upload_file(str(MODE2_FIXTURE / name), bucket, f"{MODE2_DATA}/{name}")
    s3.upload_file(str(MODE2_FIXTURE / "seeds.json"), bucket, f"{MODE2_OUTPUT}/seeds.json")
    s3.upload_file(str(MODE2_FIXTURE / "seeds.json"), bucket, f"{SIX_STORM_OUTPUT}/seeds-12.json")
    print(f"uploaded the mode2 fixture and the twelve-event seeds.json to s3://{bucket}")
    s3.upload_file(str(SLAM_FIXTURE / "watershed.geojson"), bucket, f"{SLAM_DATA}/geometry/watershed.geojson")
    index = directory_index(SLAM_FIXTURE / "aorc-cache")
    for entry in index["files"]:
        s3.upload_file(str(SLAM_FIXTURE / "aorc-cache" / entry["path"]), bucket,
                       f"{SLAM_DATA}/aorc-cache/{entry['path']}")
    s3.put_object(Bucket=bucket, Key=f"{SLAM_DATA}/aorc-cache/{DIRECTORY_INDEX}", Body=canonical_json(index))
    print(f"uploaded the slam fixture ({len(index['files'])} cache files) to s3://{bucket}/{SLAM_DATA}/")
    seed_mirror()


if __name__ == "__main__":
    main()
