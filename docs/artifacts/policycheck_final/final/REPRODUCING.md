# Reproducing the final project

The project has two distinct activities: reproducing the offline checks, analysis and PDF from retained real evidence; and collecting new model experiments with explicitly configured access and a budget. The Makefile only performs the first activity. None of its targets reads model credentials, dispatches model requests or submits to Canvas.

## Delivered directory layout

Keep `final/`, the five original `plugins/pc-*` directories, and the required historical `artifacts/evidence/` fixtures together under one project root. The final offline dataset/verifier tests use the 19 historical hand-checked local-run records; these fixtures are included in the complete code bundle and must not be omitted from a fresh extraction. They remain historical test fixtures, not final model-trial results. The scripts derive this root from their own location; do not copy only the report script to an unrelated directory. `final/datasets/oracle/` contains offline reference answers and negative controls. The experiment runner reads only public input/plan files, and neither the oracle nor historical answer-bearing fixtures belong in an agent-accessible workspace.

A code ZIP should contain the final source, Makefile, installation instructions, dataset, five unchanged plugin source trees, required `artifacts/evidence/` historical fixtures and necessary retained final evidence. It must exclude `.venv/`, other dependency environments, credentials, provider keys, account settings, private environment files and a complete vendored upstream repository. Include the existing source manifests and upstream revision references instead. A ZIP is a separate code-delivery artifact; only the report PDF goes to Canvas.

## Install a separate final environment

Use Python 3.12 and a recent `uv` installation. The project root's existing `pyproject.toml` and `uv.lock` describe the older milestone runtime and remain unchanged. The final environment has its own configuration in `final/pyproject.toml`.

From the project root:

```sh
make -C final install
make -C final test
make -C final lint
```

Installation runs `uv sync --frozen --python 3.12 --project final` (from the project root), consumes the retained `final/uv.lock`, downloads dependencies and creates `final/.venv`. The separate environment was actually installed and its offline tests and lint passed during preparation. It pins NanoAgent to upstream commit `189454718dad10404b92147b52dc07b3e6a8e598`, using the repository's `nanoagent` subdirectory. Its nine selected implementation files were compared byte-for-byte with the complete official desktop runtime used for the experiment; the retained check is `final/evidence/runtime-source-comparison.json`. This selected-file check is narrower than asserting equality of every file in the upstream repository.

SlimConfig is explicitly pinned to `c28b20bb2fe19a58a45ba7756c95451f77f56a63` (the VM's recorded version 0.20.1). This overrides NanoAgent's moving `master` dependency. Plotting/PDF versions match the prepared report environment. The new reproduction environment and its lockfile do not retroactively assert that every transitive dependency was identical in the earlier experiment environments. Actual historical runtime/dependency records remain separately retained. Use the lockfile unchanged for reproduction and freeze a new collection's dependencies before measuring.

If an already prepared interpreter is being used, select it explicitly:

```sh
make -C final test PYTHON=../.venv/bin/python
```

The early root `.venv` preflight (`final/packaging/local-runtime-preflight.json`) listed SlimConfig 0.19.0. This was a preparation interpreter, not the interpreter used for the direct-provider experiment. The RUSH VM preflight (`final/evidence/terminal-setup/runtime-preflight.json`) listed 0.20.1. The later direct experiment used `.runtime-final-direct`, whose installation placed the app dependency directory before the fallback root environment. Its `direct-runtime-preflight.json` enumerates both 0.19.0 and 0.20.1 distribution metadata because both directories are present. A retained post-run `-I` import check in `final/report/runtime-dependency-resolution.json` resolves the app's SlimConfig module and selected distribution as 0.20.1. This distinction confirms the selected import, not equality of all transitive dependencies. All three complete-runtime preflights recorded source-manifest SHA-256 `4c3c15a1057477c6f17ca3c7f30de12de0aa58914b7fa74889b2a1719a76e2fe`, checked all five independent input verifiers, and preserved isolated helper subprocesses. Same-model arms remain compared within their actual execution environment.

## Contribution and full reproduction bundle

The actual upstream contribution is [NanoAgent PR 62](https://github.com/RUSH-LAB/nanoagent/pull/62), whose scope is the core harness example files. Its draft/status is recorded separately in `final/report/project.json`; a PR link does not imply that it was merged. The complete reproduction bundle (plugins, dataset, retained evidence, Makefile, tests, analysis and PDF tools) is a separate deliverable. `reproduction_url` must be filled from an actual release/upload receipt before the report claims that this bundle is available. The presence of PR 62 alone does not establish delivery of that full bundle.

## Offline analysis, main plot and report

The experiment owner supplies actual completed directories. Paths passed through the Makefile are relative to the project root. For example, replace the illustrative directory names below with the delivered evidence paths:

```sh
make -C final analyze \
  PRIMARY_RUN=final/evidence/ACTUAL_RUSH_COLLECTION \
  SECONDARY_RUN=final/evidence/ACTUAL_DIRECT_COLLECTION \
  SUPPLEMENTARY_RUN=final/evidence/ACTUAL_LATER_BASELINE_EXPLORATION
make -C final plot PRIMARY_RUN=final/evidence/ACTUAL_RUSH_COLLECTION
make -C final report PRIMARY_RUN=final/evidence/ACTUAL_RUSH_COLLECTION
```

Supply the same model collection variables to each command. Omit `SECONDARY_RUN` or `SUPPLEMENTARY_RUN` when that real collection is not available; do not create dummy evidence. The defaults deliberately require `PRIMARY_RUN` until the owner freezes actual paths. `analyze` and `plot` both run the same auditing and plotting script, so each plot is derived from freshly checked raw evidence rather than a potentially edited summary. `report` runs that audit and plot pipeline before building the PDF. These commands may launch deterministic verifier subprocesses but never a model.

The old interrupted second-model attempt must never be supplied as a completed `SECONDARY_RUN`. The separately frozen compatibility comparison uses `model_2-v3`; the old `model_2-v2` remains an incomplete probe. After the new collection contains all 210 actual positions, use:

```sh
make -C final report \
  PRIMARY_RUN=final/evidence/comparison/model_1-v2 \
  SECONDARY_RUN=final/evidence/comparison/model_2-v3 \
  SUPPLEMENTARY_RUN=final/evidence/supplementary/model_2-v2 \
  INCOMPLETE_PROBE=final/evidence/comparison/model_2-v2
```

`INCOMPLETE_PROBE` maps to the analyzer's `--incomplete-probe-root`. It retains the observed 32 of 210 planned positions and all failures in separate tables and CSV; the 178 unexecuted positions are not invented. It is excluded from primary estimates and plots. Its observed call counts, empty API responses, missing submissions and final local admission rejection describe this provider/adapter/harness path, not an isolated test of the model's intrinsic ability. The final as-of cumulative key usage must not be added to earlier delayed ledger readings or run deltas.

The direct equivalent for the actual complete report, and standalone script generating the main plot, is:

```sh
final/.venv/bin/python final/tools/analyze_results.py \
  --comparison-root final/evidence/comparison/model_1-v2 \
  --comparison-root final/evidence/comparison/model_2-v3 \
  --supplementary-root final/evidence/supplementary/model_2-v2 \
  --incomplete-probe-root final/evidence/comparison/model_2-v2
final/.venv/bin/python final/tools/build_final_report.py
```

All four evidence arguments are needed to reproduce the report's full disclosures. Supplying only the primary `--comparison-root` omits the later exploration and interrupted second-model probe. The interruption archive uses its default retained path and remains included automatically.

The analyzer requires every planned request, both arms, matching protocol and input hashes, retained actual calls/usage/output, and fresh independent verification. It keeps failures, leaves missing provider token fields unknown, rejects mixed environments and duplicate evidence collections, and includes cold warm-up in the full A,A,A',A' sequence. The ordinary report builder rejects partial analysis. `--allow-partial --no-plots` exists only for diagnostics and cannot produce a final report.

The separately archived interrupted RUSH attempt remains under `final/evidence/interruptions/rush-session-01`. Preserve it in the evidence bundle: it contains extra actual model starts and one returned usage record, with the remaining usage unknown. The analyzer checks its hashes and derives this overhead without filling missing measurements with zero. Resuming one unfinished position does not remove the earlier completed positions. Because coverage trial t2 has its baseline and modified arms in different sessions, the output also includes `session-sensitivity.csv`: primary n=5 versus n=4 after excluding only that documented pair. Both results are reported; the full primary figure remains unchanged. The apparent one-hour session limit is a qualified explanation, not an independently captured server timeout verdict.

After 80 primary positions had completed, session 02 stopped normally at its call-headroom boundary. A later official resume could not recover the old workspace, so the operator restored the saved 80 result records and history to a fresh session without rerunning completed positions. The bounded reconstruction procedure and dependency selections are in `final/packaging/REBUILD_ENVIRONMENT.md` and `rebuild-dependencies.txt`. The unchanged complete NanoAgent digest, model, settings, public data and four experiment sources remain required. A proposed reconstruction procedure is not itself evidence of a successful new preflight; retain the actual new check separately before collecting further results.

The old dependency inventory includes duplicate versions of `httpx`, `idna`, `pydantic` and `pydantic-core`, without selected import paths or full package-file hashes. The reconstruction selects old-observed versions, but their prior effective selection is not proven. Neither a matching NanoAgent digest nor a successful new preflight establishes byte-identical transitive dependencies across sessions. Later session transitions take place at whole paired-sequence boundaries; coverage t2 is the separately disclosed cross-session exception. Fixed experimental sources and settings must not be described as proof that every condition across the entire study was identical. CLI session `cost_usd` is a separately labeled session measurement, not a cumulative key invoice and not an amount to add to account snapshots.

Outputs go to `final/report/analysis/` (audit JSON, CSV tables, per-model main plots in PNG and PDF) and `final/report/Project_Final_Report.pdf`. Update `final/report/project.json` only with actual delivery URLs and receipts. Render and visually inspect every PDF page after building it; the build receipt intentionally starts with layout review pending. Neither a generated PDF nor an upstream PR establishes a Canvas submission.

## Collecting new model evidence

Read `final/experiment/README.md` for the original baseline contract and `final/packaging/README.md` for the full-runtime installation and isolated-helper checks. The compact RUSH CLI export alone lacked the plugin runtime needed here. The repaired complete runtime successfully executed a real three-call pilot, but setup attempts and pilots are outside the formal dataset. Pilot 01 has no retained structured result and an unknown call count; pilot 02 and pilot 03 have separately supported zero-call failures. See `final/docs/setup-attempts.json` and report metadata for exact evidence boundaries.

The run CLI can be inspected without credentials:

```sh
final/.venv/bin/python final/experiment/baseline.py --help
final/.venv/bin/python final/experiment/comparison.py --help
```

Use the same complete NanoAgent source and fixed settings for both arms of each model; use a new evidence directory, keep all failures and freeze source/dependency identities before any paid dispatch. Follow the authenticated RUSH gateway setup for the RUSH environment. The separately authorized direct-provider adapter requires its own explicitly configured limited key and budget guard. Never put keys in code, reports or model-visible data. New model calls are intentionally absent from Makefile targets.

Direct-provider wall time includes GET `/key` admission checks before actual model dispatches. Both arms use the same check, but verified history hits make neither model calls nor admission requests. Their measured wall-time reduction includes this avoided overhead; the separate `model_time_s` excludes admission. Cross-environment latency differences are not an estimate of the improvement's effect.

## Gemini compatibility revision

`final/recovery/README.md` documents the separately versioned second-model comparison. Both v3 arms receive the same explicit nullable-field and post-submission completion instruction. The history library remains byte-identical; only the history switch differs between the arms. These are within-configuration estimates, not a controlled comparison between RUSH and Gemini. The old 32-position probe is preserved, including 19 accepted submissions that failed before the original runner completed its final verification; their post-hoc valid verdicts do not change the original outcomes.

The new budget guard inherits the original ledger and permits only bounded read-only accounting retries, with a monotonic high-water mark. `source-freeze-v3.json`, the new protocol and the independent audit bind the implementation, public dataset, effective prompts and raw results. The five-task compatibility pilot is separate from the formal 210 positions and is not a second pre-improvement Task 0 model. A complete collection may contain failures; every planned position must have a real retained outcome, and reduced usage accompanied by failed tasks must not be interpreted as a quality-preserving speedup.
