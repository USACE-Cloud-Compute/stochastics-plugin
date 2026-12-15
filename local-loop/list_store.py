"""List the local loop's model-library objects with their sizes and SHA-256 (the run receipt).

Runs inside the plugin image: ``docker compose -f local-loop/docker-compose.yaml run --rm --entrypoint python
seed /local-loop/list_store.py``. Development tooling only.
"""

from __future__ import annotations

import hashlib
import os

import boto3


def main() -> None:
    """Print every object under ``model-library/`` of the FFRD bucket, sorted by key."""
    s3 = boto3.client("s3", endpoint_url=os.environ["FFRD_AWS_ENDPOINT"],
                      aws_access_key_id=os.environ["FFRD_AWS_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["FFRD_AWS_SECRET_ACCESS_KEY"],
                      region_name=os.environ["FFRD_AWS_DEFAULT_REGION"])
    bucket = os.environ["FFRD_AWS_S3_BUCKET"]
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="model-library/"):
        keys.extend(item["Key"] for item in page.get("Contents", []))
    for key in sorted(keys):
        data = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        print(f"{hashlib.sha256(data).hexdigest()}  {len(data):>8}  {key}")


if __name__ == "__main__":
    main()
