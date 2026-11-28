# AWS Batch compute manifests (unverified)

One compute manifest per action for cloud compute on AWS Batch, with the plugin manifest
[`../plugin/stochastics-plugin.json`](../plugin/stochastics-plugin.json) (image
`ghcr.io/usace-cloud-compute/stochastics-plugin:<version>`, credentials from AWS Secrets Manager).

**No AWS run has been made with these manifests.** Each carries the tag `"verified": "false"`. They are the local
manifests named by their `local_manifest` tag with three changes: `plugin_definition` names the AWS plugin
manifest, `retry_attempts` is 2 (exit codes 4 and 5 are retryable), and `resource_requirements` and `job_timeout`
size the job from the measured resource table in [`docs/runtime-reference.md`](../../docs/runtime-reference.md).
An action without a measured row keeps the plugin manifest's 2 vCPU and 8 GiB. The payload attributes, stores
and keys are the samples' (the repository fixtures); a study replaces them with its own, as the
[FFRD tutorial](../../docs/guide/ffrd-tutorial.md) does locally.

| Action | vCPU | Memory (MiB) | Job timeout (s) | Sized from |
|---|---|---|---|---|
| `build-domain` | 2 | 8192 | 7200 | not measured: the plugin manifest's placeholder |
| `build-catalog` | 2 | 8192 | 14400 | not measured as an action; the study catalog build took 5,073 s at 1.55 GB (Duwamish v2) |
| `prepare` | 2 | 4096 | 1800 | Duwamish v2 kernels: 87 s, 2.6 GB |
| `sample-events` | 2 | 4096 | 3600 | Duwamish v2 composition, 100 years: 185 s, 2.6 GB; the v2 importance arm 1,177 s |
| `export-event` | 2 | 6144 | 1800 | Duwamish v2 events: 90 s for a process's first, 8 to 10.4 s after, 3.13 GB at most |
| `resample-catalog` | 2 | 8192 | 1800 | not measured: the plugin manifest's placeholder |
| `assemble-frequency` | 2 | 4096 | 1800 | Duwamish v1, five events: 2.0 s |
| `run-study` | 2 | 6144 | 14400 | Duwamish v2 study: 7,566 s, 3.00 GB |
