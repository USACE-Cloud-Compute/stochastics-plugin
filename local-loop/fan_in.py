"""Enumerate a per-event run's recipes in the local store and assemble them with the engine's fan-in.

Runs inside the plugin image after ``manifests/compute/local-loop-cc.compute.json`` (``docker compose ... run --rm
--entrypoint python seed /local-loop/fan_in.py``). Development tooling, standing in for the frequency-curve plugin
(HYDRO-4010), which owns the fan-in and routes the responses: here no event has responses, so every routed event
is a missing event and the table shows the weights and the run's provenance. The keys come from a template and the
run's event numbers (``stochastics_plugin.cc_runs``), never from a listing; each recipe directory is read through its
``.files.json`` index.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import boto3

from stochastics_plugin.cc_runs import cc_event_numbers, event_key, gather_cc_events
from stochastics_plugin.checkpoint import DIRECTORY_INDEX

RUNS = {
    "storm-transposition": ("model-library/six-storm-fixture/baseline/simulations/recipes/cc-run/events/{event_number}",
                            1, 12),
    "rainfall-frequency": ("model-library/mode2-fixture/baseline/simulations/recipes/mode2-run/events/{event_number}",
                           3, 4),
}


def main() -> int:
    s3 = boto3.client("s3", endpoint_url=os.environ["FFRD_AWS_ENDPOINT"],
                      aws_access_key_id=os.environ["FFRD_AWS_ACCESS_KEY_ID"],
                      aws_secret_access_key=os.environ["FFRD_AWS_SECRET_ACCESS_KEY"],
                      region_name=os.environ["FFRD_AWS_DEFAULT_REGION"])
    bucket = os.environ["FFRD_AWS_S3_BUCKET"]
    work = Path(tempfile.mkdtemp())
    report = {}
    for name, (template, realizations, events) in RUNS.items():

        def recipe_of(number: int, template: str = template, name: str = name) -> Path | None:
            key = event_key(template, number)
            try:
                index = json.loads(s3.get_object(Bucket=bucket, Key=f"{key}/{DIRECTORY_INDEX}")["Body"].read())
            except s3.exceptions.NoSuchKey:
                return None
            target = work / name / str(number)
            for entry in index["files"]:
                path = target / entry["path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                s3.download_file(bucket, f"{key}/{entry['path']}", str(path))
            return target

        numbers = cc_event_numbers(0, realizations, events)
        gathered = gather_cc_events(numbers, 0, events, realizations, recipe_of, lambda number: None)
        run = gathered.table(targets=["peak_flow"])
        weights = [float(w) for w in run.table.weight]
        report[name] = {"events": len(gathered.events), "absent": gathered.absent_event_numbers,
                        "weights": weights, "provenance": json.loads(json.dumps(run.provenance, default=str))}
    json.dump(report, sys.stdout, indent=2, sort_keys=True)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
