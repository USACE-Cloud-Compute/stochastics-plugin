# Study run: `run-study`

`run-study` runs a storm-transposition study in one job and publishes the study arm's bundle: the folder that
`sample-events` reads with `transposition_generator: study-recipe` (see [Sampling decisions](sample-events.md)).
It calls the Stochastics study runner, `stochastics.study.sst_run.run_study`, with the study's own steps
(`stochastics.study.sst_steps.STEPS`). The steps cover the catalog build, its QA/QC and gates, the normalized
catalog, the normal grid, the storm weights, the lapse-rate tables and the report page. The plugin decides nothing
of its own. After the run it checks the bundle with `stochastics.recipe.study.read_study_bundle` and publishes it
only if the reader accepts it.

## Inputs

| Data source | Content |
|---|---|
| `study_folder` | the study folder, fetched whole: the study file and every file it names relative to itself |

| Attribute | Meaning | Default |
|---|---|---|
| `study_file` | the study file, relative to the folder; a path outside the folder is refused | `study.json` |
| `steps` | the steps to run (the runner's `only`); an unknown name is refused before the run | every step |
| `force` | rerun every chosen step even when its stamp is current | `false` |

The study file's paths (`data_dir`, `out_dir`, the watershed, the domain, the catalog) resolve relative to the study
file, so they name the files of the fetched folder. A path that names an environment variable needs that variable
set in the container.

## Outputs

| Data source | Content |
|---|---|
| `study_bundle` | the bundle, laid out where the bundle reader looks (below), with its `.files.json` index |
| `run_record` (optional) | `report.html`, `run_receipt.json`, `gates.json`, `timings.csv` and `run_inputs.json` from the out folder, each one the run wrote |

Each file goes where the bundle reader looks for it, wherever the study file put it:

- the tables of the study's `out_dir/rainfall` go under `out/rainfall`;
- the source catalog and the normalized blob go under `catalog/`. The study step writes the blob beside the source
  catalog, or in its overflow folder; the published `normalized_catalog.json` names the `catalog/` copy;
- the geometry goes in as `geometry.npz`;
- the data folder's other bundle files keep their paths: the normal grids, the elevation grid and the lapse
  estimates.

The study's working arrays and step stamps are left out. `sample-events` and `prepare` fetch the bundle as their
`study_bundle` input (kind `study-bundle`). A file the bundle needs that the study did not write is refused as an
input error, and so is a bundle the reader cannot read.

## A stopped gate or a deferred step

When a step fails a gate, the runner does not run the later steps, though it still draws the report page. The action
then refuses the run (exit code 3, an input error). The message names the gate, the step, and each failing check
with what was found and what to do. A step that deferred its work is refused the same way, because the bundle is
unfinished. Its verdict is a warning that retries: for example, too little free disk for the normalized blob, or a
temperature the step cannot fill. Either way nothing is published, so no half-finished bundle reaches
`sample-events`. A failure inside a step that is not a refusal (a corrupt file, say) keeps its own error class.

## Worked payload

`payloads/run-study.payload.json` (abridged):

```json
{
  "inputs": [{"name": "study_folder", "paths": {"default": "{ATTR::scenario}/data/studies/duwamish-sop-v2"}, "store_name": "FFRD"}],
  "outputs": [{"name": "study_bundle", "paths": {"default": "{ATTR::scenario}/data/bundles/duwamish-sop-v2"}, "store_name": "FFRD"},
              {"name": "run_record", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/studies/duwamish-sop-v2"}, "store_name": "FFRD"}],
  "actions": [{"name": "run-study", "type": "run-study", "attributes": {"study_file": "study.json"}}]
}
```

The bundle key is the one the Duwamish presets of `sample-events` read
(`payloads/duwamish-sop-v2-naive.payload.json`).

## Cost

The study runner's cost is the study's: the catalog build reads the AORC record, and the folder is fetched whole.
The plugin adds one copy of the bundle files and one bundle read. For the Duwamish SOP v2 arm the bundle is
4.6 GB, 1.7 GB of it the source catalog.
