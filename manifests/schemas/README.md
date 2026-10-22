# Vendored schema

`compute-manifest-schema.json` is copied byte for byte from `USACE-Cloud-Compute/cloudcompute-cli` at commit
`b7cca2a` (`src/compute-manifest-schema.json`, MIT licence, Copyright (c) 2025 USACE). The tests validate every
compute manifest under `manifests/compute/` against it after removing the `depends-on` key, which `cccli` reads
beside the schema (`CmdLineManifest.DependsOn` in its `cmd/compute.go`). Refresh it when the pinned `cccli`
changes.
