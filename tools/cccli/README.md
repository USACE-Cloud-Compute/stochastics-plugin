# Reproducible local cccli patch build

This directory carries fixes for the pinned cloud-compute execution stack. It
does not claim upstream adoption or replace an official release.

`cloudcompute` 523cd82 returns shallow event templates to concurrent submission.
Manifest maps, nested payload values and environment slices must be owned by each
submission; tagging/provider mutation must not change another job or the template.
Worker errors must reach the caller. The patch copies mutable submission data
before dispatch, preserves concrete numeric types and preassigned payload IDs,
and returns wrapped aggregate errors. Invalid concurrency is refused.

`cloudcompute-cli` b7cca2a's local completion loop ignores failed terminal jobs and
status-query errors. The patch waits for active jobs to terminate, requires every
reported terminal state to be SUCCEEDED and returns a nonzero command result for
failure, missing status or unknown terminal states. Cloud-provider submission
remains asynchronous. Job-store construction errors also stop the command.

## Build

From the plugin checkout, with Python 3.12+, Git and Docker:

```text
python tools/cccli/build.py out/cccli-qualified
docker build -f tools/cccli/Dockerfile -t cccli:stochastics-patched out/cccli-qualified
```

The output directory must not exist. Local reference repositories can be passed
with `--core-repository` and `--cli-repository`; the commits are still exact pins.
The build checks patch applicability, runs race-enabled Go regressions, builds
Linux and Windows binaries and runs the Windows regressions natively on Windows.
It emits `build-receipt.json` with input/output hashes, toolchain and module pins.
Retain the command's complete output alongside the receipt. A missing receipt or
failed command is not a successful build.

The SDK pin matches cccli. The script removes the core module's original absolute
developer-machine replacement only inside the generated workspace. It applies a
build-local core replacement so the binary includes the verified patch.

## Limits

The patch is scoped to submission ownership/error propagation and CLI completion
reporting. It is not a certification of every provider, cancellation policy,
cloud scale, scientific workflow or deployment. Linux tests in Docker Desktop
remain Windows-host evidence; qualify the workflow again with an independent
Linux host/daemon. Preserve upstream dependency/failure obligations separately.

Upstream licenses are retained as `LICENSE-cloudcompute` and
`LICENSE-cloudcompute-cli`. Public issue reports must use standalone reproductions
and omit private coordination records, credentials and user data.

## Session 6 qualification receipt

The pinned patch build completed with Go 1.25.0, race regressions at submission
concurrency 1, 2 and 10, native Windows tests and native Ubuntu tests. The test
selection checks prototype immutability, nested arrays/maps, preserved payload
identity and submission/payload/store/processor/generator failures. The current
upstream core at 71d2ea4 also fails the unchanged bounded regressions and passes
with the proposed patch (its newer provider/store signatures are respected).

The existing six-event planner/export loop completed on Windows/Docker Desktop
and independently on Ubuntu 24.04 WSL2's own Docker Engine, then skipped all 12
jobs on repeat with unchanged per-host object hash inventories. This loop uses
cccli's submission concurrency 10 and provider execution concurrency 1. It
qualifies concurrent submission and serial provider completion; higher provider
execution concurrency and the broader recovery matrix remain Session 10 work.
A real plugin process exiting 23 caused the patched local CLI to exit 1.

The source plugin/engine images remain the Session 5 snapshot. Runtime optional
floors, missing native interfaces, upstream adoption, broader deployment and
scientific acceptance are separate open obligations. Source issue drafts under
`upstream-reports/` contain synthetic reproductions and proposed patches only.
The durable raw receipts and binary hashes are recorded in Hydro-Program's
`audit/session-notes/2026-10-27-stochastics-session6/final/` evidence package.
