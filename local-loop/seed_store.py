"""Create the local loop's buckets and upload the six-storm fixture at the keys the compute manifests read.

Runs inside the plugin image (it carries boto3) from ``docker compose ... run --rm seed``. Development tooling
only: the plugin itself reaches stores through the cloud-compute SDK.
"""

from __future__ import annotations

import os
from pathlib import Path

import boto3

FIXTURE = Path("/fixture")
DATA = "model-library/six-storm-fixture/baseline/data"
OBJECTS = {
    f"{DATA}/catalog/synthetic-six-storm.pyhcatlg": "synthetic-six-storm.pyhcatlg",
    f"{DATA}/geometry/watershed.geojson": "watershed.geojson",
    f"{DATA}/geometry/transposition-domain.geojson": "transposition-domain.geojson",
}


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


def main() -> None:
    """Create both buckets and upload the fixture."""
    ensure_bucket(client("CC"), os.environ["CC_AWS_S3_BUCKET"])
    s3 = client("FFRD")
    bucket = os.environ["FFRD_AWS_S3_BUCKET"]
    ensure_bucket(s3, bucket)
    for key, name in OBJECTS.items():
        s3.upload_file(str(FIXTURE / name), bucket, key)
        print(f"uploaded s3://{bucket}/{key}")


if __name__ == "__main__":
    main()
