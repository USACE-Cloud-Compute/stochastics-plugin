"""Build the pinned local HMS consumer; never publish the resulting image.

Supply the separately obtained HEC-HMS Linux archive. Exact runtime bytes and
source revisions are required. The output directory must not already exist.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

RUNNER = "6ebfd39bdbe92559181d7efe0f631678332c467b"
SDK = "2098f16332283fd7af5dccbbfd882e03784d4af8"
HMS_SHA256 = "c9cc1b898bce6d147c7d95a005bfe84b00e095622beb1624af68f900d7a5aa7c"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--hms-archive", required=True, type=Path)
    parser.add_argument("--tag", default="hms-runner:stochastics-rehearsal")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    with args.hms_archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != HMS_SHA256:
            raise ValueError("Expected unchanged HEC-HMS 4.13-beta.6 Linux archive")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    for name, repository, commit in [("runner", "hms-runner", RUNNER), ("sdk", "cc-java-sdk", SDK)]:
        path = output / name
        subprocess.run(["git", "clone", "https://github.com/USACE-Cloud-Compute/" + repository + ".git",
                        str(path)], check=True)
        subprocess.run(["git", "checkout", "--detach", commit], cwd=path, check=True)
        actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=path, text=True).strip()
        if actual != commit:
            raise ValueError("Source revision mismatch")
    gradle = output / "sdk/build.gradle"
    text = gradle.read_text(encoding="utf-8")
    old = "implementation files('/TileDB-2.26.2/TileDB-Java/build/libs/tiledb-java-0.28.2-SNAPSHOT.jar')"
    if text.count(old) != 1:
        raise ValueError("SDK build dependency differs from the inspected source")
    gradle.write_text(text.replace(old, "implementation 'io.tiledb:tiledb-java:0.28.1'"), encoding="utf-8")
    shutil.copyfile(args.hms_archive, output / "hec-hms.tar.gz")
    shutil.copyfile(Path(__file__).with_name("Dockerfile"), output / "Dockerfile")
    receipt = {"runner": RUNNER, "sdk": SDK, "hms_sha256": HMS_SHA256,
               "sdk_build_only_override": "TileDB developer-local 0.28.2-SNAPSHOT -> Maven Central 0.28.1",
               "limit": "Local execution qualification, not upstream adoption, hydrologic acceptance or publication"}
    (output / "sources.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    if not args.prepare_only:
        subprocess.run(["docker", "build", "-t", args.tag, "."], cwd=output, check=True)
        image = subprocess.check_output(["docker", "image", "inspect", args.tag], text=True)
        (output / "image.json").write_text(image, encoding="utf-8")


if __name__ == "__main__":
    main()
