"""Build and test a pinned cccli with the local concurrency/completion patches.

Requires Git, Docker, and Python 3.12+. Uses a new output directory, a pinned Go
image, and public source commits. No repository credentials or cloud services are
needed. The resulting binary is a patched local build, not an upstream release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
from pathlib import Path

CORE = "523cd82cbe02ea3edf0b03fc799aff26259493fe"
CLI = "b7cca2a917332db3dae88a0d0a9293bee2c2fda9"
SDK = "v0.0.0-20260520131922-16e50398a66a"
IMAGE = "golang@sha256:81dc45d05a7444ead8c92a389621fafabc8e40f8fd1a19d7e5df14e61e98bc1a"


def run(args: list[str], *, cwd: Path | None = None) -> None:
    """Run an explicit argument vector, stopping on any failed build gate."""
    subprocess.run(args, cwd=cwd, check=True)


def digest(path: Path) -> str:
    """Return a streaming SHA-256 of an immutable build input or output."""
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def main() -> None:
    """Clone exact sources, verify/apply patches, test and build both host binaries."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New build directory; existing paths are refused")
    parser.add_argument("--core-repository", default="https://github.com/USACE-Cloud-Compute/cloudcompute.git")
    parser.add_argument("--cli-repository", default="https://github.com/USACE-Cloud-Compute/cloudcompute-cli.git")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    here = Path(__file__).resolve().parent
    for name, source, commit, patch, test_path in (
        ("cloudcompute", args.core_repository, CORE, "cloudcompute.patch", "closeout_concurrency_test.go"),
        ("cli", args.cli_repository, CLI, "cloudcompute-cli.patch", "src/cmd/closeout_completion_test.go"),
    ):
        checkout = output / name
        run(["git", "clone", "--no-checkout", source, str(checkout)])
        run(["git", "-c", "core.autocrlf=false", "checkout", "--detach", commit], cwd=checkout)
        run(["git", "apply", "--check", str(here / "patches" / patch)], cwd=checkout)
        run(["git", "apply", str(here / "patches" / patch)], cwd=checkout)
        shutil.copyfile(here / "tests" / Path(test_path).name, checkout / test_path)

    # Remove upstream's developer-local SDK replacement; use the SDK version
    # already selected by cccli. The core replacement is build-local and never
    # changes the published plugin's Python dependencies or upstream modules.
    commands = "\n".join([
        "set -eu",
        "cd /work/cloudcompute",
        "go mod edit -dropreplace github.com/usace-cloud-compute/cc-go-sdk",
        f"go mod edit -require github.com/usace-cloud-compute/cc-go-sdk@{SDK}",
        "go mod tidy",
        "go test -race -count=5 .",
        "go test -race -c -o /work/core-linux.test .",
        "GOOS=windows CGO_ENABLED=0 go test -c -o /work/core-windows.test.exe .",
        "cd /work/cli/src",
        "go mod edit -replace github.com/usace-cloud-compute/cloudcompute=/work/cloudcompute",
        "go test -race -count=1 ./cmd ./internal/utils",
        "go test -race -c -o /work/cli-linux.test ./cmd",
        "GOOS=windows CGO_ENABLED=0 go test -c -o /work/cli-windows.test.exe ./cmd",
        "CGO_ENABLED=0 go build -trimpath -o /work/cccli ./cmd",
        "GOOS=windows CGO_ENABLED=0 go build -trimpath -o /work/cccli.exe ./cmd",
        "go version > /work/go-version.txt",
        "go list -m all > /work/go-modules.txt",
    ])
    (output / "build.sh").write_text(commands + "\n", encoding="utf-8", newline="\n")
    run([
        "docker", "run", "--rm", "--mount", f"type=bind,source={output},target=/work",
        "--mount", "type=volume,source=stochastics-cccli-go-mod,target=/go/pkg/mod",
        "--mount", "type=volume,source=stochastics-cccli-go-build,target=/root/.cache/go-build",
        IMAGE, "bash", "/work/build.sh",
    ])
    if platform.system() == "Windows":
        for binary in ("core-windows.test.exe", "cli-windows.test.exe"):
            run([str(output / binary), "-test.run=TestCloseout", "-test.v"])
    inputs = [here / "build.py", *sorted((here / "patches").glob("*.patch")),
              *sorted((here / "tests").glob("*.go")), *sorted(here.glob("LICENSE-*"))]
    receipt = {
        "schema_version": 1, "kind": "local-patched-build", "core_commit": CORE,
        "cli_commit": CLI, "sdk_version": SDK, "builder_image": IMAGE,
        "host": platform.platform(), "native_windows_tests": platform.system() == "Windows",
        "inputs": {path.relative_to(here).as_posix(): digest(path) for path in inputs},
        "outputs": {name: digest(output / name) for name in
                    ("cccli", "cccli.exe", "core-windows.test.exe", "cli-windows.test.exe",
                     "core-linux.test", "cli-linux.test", "go-modules.txt")},
        "limits": "Unit/race/build evidence only. No local-loop, scientific or upstream-release acceptance.",
    }
    (output / "build-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
