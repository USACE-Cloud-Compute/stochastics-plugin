# Contributing to stochastics-plugin

Bug reports, reproducible payloads and validation results are welcome through
[GitHub issues](https://github.com/USACE-Cloud-Compute/stochastics-plugin/issues).
Discuss proposed changes before opening a pull request. Follow the
[code of conduct](CODE_OF_CONDUCT.md).

## Development

Follow the [README installation steps](README.md#install), using Python 3.12,
.NET 10 and the recorded Stochastics, Numerics and SDK identities. From the repository
root, using the environment's Python executable:

```sh
python -m ruff check src tests scripts
python -m pytest -q
```

Run the applicable tests on Windows and Linux separately. Retain versions, source
commits, input hashes, commands, counts, skips and failures. Exercise installed
wheel/sdist packages outside the checkout for packaging changes. Local containers
must identify their host; skipped CI jobs do not establish runtime qualification.

Keep scientific calculations in Stochastics. Adapter changes must preserve seed
identity, declared data sources, units, CRS, exact event identifiers, checkpoint
integrity and exit-code behavior. Test malformed inputs and interrupted publication
as well as successful payloads. Never change reference results or tolerances simply
to pass a check. Update the affected guide, schema and examples together.

Report bugs with a minimal payload, redacted logs, platform/dependency identities
and expected versus observed behavior. Do not include credentials or restricted
study inputs. Report sensitive security concerns privately through the maintainer
contact in [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

Contributions use the repository's [0BSD license](LICENSE). Preserve third-party
notices and distinguish scientific validation from adapter parity. The
[citation metadata](CITATION.cff) describes the software; record the tested commit
alongside its development version.
