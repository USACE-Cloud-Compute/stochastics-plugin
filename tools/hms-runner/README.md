# Pinned local HMS consumer

Build a local image using Python 3.12+, Git and Docker:

```text
python tools/hms-runner/build.py out/hms-consumer --hms-archive /path/to/hec-hms-4.13-beta.6-linux64.tar.gz
```

The unchanged runtime archive is available from the [HEC Maven repository](https://www.hec.usace.army.mil/nexus/repository/maven-public/mil/army/usace/hec/hec-hms/4.13-beta.6-linux64/hec-hms-4.13-beta.6-linux64.tar.gz).
Its required SHA256 is in `build.py`. The tool refuses an existing output directory
or different runtime bytes. `--prepare-only` checks and stages sources without
building. No image is pushed. HEC and dependency distribution terms remain their
own; the runtime archive is not vendored in this repository.

The runner is pinned to `6ebfd39bdbe92559181d7efe0f631678332c467b` and its compatible
Java SDK 1.0.0 source to `2098f16332283fd7af5dccbbfd882e03784d4af8`. SDK 1.1.2 lacks
the `PluginManager.logMessage(Message)` method this runner uses. The only SDK
build override replaces its developer-local TileDB snapshot jar with Maven
Central 0.28.1; no runner or SDK Java source is changed. Base images are digest
pinned. System packages and Maven dependency resolution still require network
access: this is a reproducible source recipe, not a bit-reproducible offline build.

Freeze the selected existing HMS run, basin, meteorologic model, control and all
referenced files before execution. Read the selected run's `DSS File` explicitly
and exclude cached output. Use separate fresh directories for direct and runner
execution with identical input bytes and this same runtime. Compare every
output series' values, dates, units, intervals and types; binary DSS file hashes
alone are not a value comparison. Inspect HMS diagnostics even when Java exits
zero. Missing forcing or HMS default substitutions remain scientific limitations.

The Session 10 Blakely rehearsal compares 171 output series on Windows Docker
Desktop and a separate Ubuntu daemon. A derived 192-hour gage export uses only
the original finite rainfall and an explicitly shorter control; the unchanged
576-hour baseline and its missing-rainfall warnings remain separately recorded.
This does not qualify sampled Mode 2 recipes, RAS/DST ownership, strict Trinity,
all HEC consumers or paid AWS deployment. See [consumer contracts](../../docs/consumer-contracts.md).
