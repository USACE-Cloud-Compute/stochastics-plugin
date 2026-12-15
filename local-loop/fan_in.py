"""Read a planned run's slice index from the local store and show the jobs its fan-in reads.

Runs inside the plugin image after ``manifests/compute/local-loop-plan.compute.json`` (``docker compose ... run --rm
--entrypoint python seed /local-loop/fan_in.py``). Development tooling that shows what ``assemble-frequency`` joins
for a planned run: the planner's recipe (read through its ``.files.json`` index, without its event chunks) and the
slice index, which names every event job, its rows and its slice. No job computes a position or a weight: every
weight is the recipe's.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import boto3

from stochastics_plugin.checkpoint import DIRECTORY_INDEX

PLAN = "model-library/shg-storms-fixture/baseline/simulations/recipes/shg-plan"


def main() -> int:
    from stochastics.recipe.parquet import read_recipe
    from stochastics.recipe.slices import SliceIndex

    s3 = boto3.client("s3", endpoint_url=os.environ["FFRD_AWS_ENDPOINT"],
                      aws_access_key_id=os.environ["FFRD_AWS_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["FFRD_AWS_SECRET_ACCESS_KEY"],
                      region_name=os.environ["FFRD_AWS_DEFAULT_REGION"])
    bucket = os.environ["FFRD_AWS_S3_BUCKET"]
    work = Path(tempfile.mkdtemp())
    index = json.loads(s3.get_object(Bucket=bucket, Key=f"{PLAN}/recipe/{DIRECTORY_INDEX}")["Body"].read())
    for entry in index["files"]:
        if entry["path"].startswith("events-"):
            continue
        path = work / "recipe" / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        s3.download_file(bucket, f"{PLAN}/recipe/{entry['path']}", str(path))
    recipe = read_recipe(work / "recipe", events=False)
    slices = SliceIndex.from_document(json.loads(s3.get_object(Bucket=bucket, Key=f"{PLAN}/slices/index.json")
                                                 ["Body"].read()))
    jobs = [{"number": slices.first_job_number + job, "rows": list(slices.job_rows(job)),
             "slice": slices.slices[slices.slice_of_job(job)].file} for job in range(slices.jobs)]
    report = {"recipe_fingerprint": recipe.fingerprint, "jobs": jobs, "routed": slices.routed}
    json.dump(report, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
