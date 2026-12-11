# Analysis and report artifact contract

This describes the prepared pipeline. A schema description is not an experiment result.

## Required comparison collection

Each `--comparison-root` contains one `protocol.json` and complete request records selected by its `model_slot`. The frozen `final/datasets/plan.json` determines expected sequence IDs, arms, positions, case IDs and roles. For each completed model collection, this is 25 four-request sequences per arm plus five fresh controls per arm: **210 evaluated request positions**. The delivered RUSH v2 and separately frozen Gemini v3 collections total **420 positions**. A completed position may be a retained failure; completeness does not mean universal success.

A request directory contains:

- `comparison.json`: the actual measured result plus sequence/arm/role metadata.
- `input.json`: exactly the frozen case's `arguments`.
- `model-calls.json`: actual observed model-call records, each with normalized usage where available.
- For an uncached request: `events.jsonl`, with actual `task.result` and `task.verdict` when reached; `prompt.json` when setup completed.
- For a result-history hit: `hit-verification.json`, with its actual new deterministic verdict and an empty `model-calls.json`.

`comparison.json` identity fields are `case_id`, `plugin`, `task`, `model`, `settings`, `settings_sha256`, `plugin_source_sha256`, `original_harness`, `sequence_id`, `sequence_kind`, `arm`, `trial`, `family`, `request_index` and `request_role`. Measurements are `success`, `failure_stage`, `failure`, `output`, `verdict`, `model_calls`, `wall_s`, `history_hit` and `usage`.

Both the protocol and its requests retain `execution_environment`. Each same-model paired comparison must keep this environment fixed. Separate direct-provider runs can supply an additional model, but are not pooled with RUSH terminal latency. Later baseline exploration is accepted through `--supplementary-root` and labeled `post_implementation_supplementary_baseline_exploration`; it cannot be relabeled as earlier RUSH app exploration.

In direct-provider runs, `wall_s` includes a GET `/key` budget check before each actual model dispatch. Both arms share this guard, but a verified result-history hit has zero dispatches and zero admission requests. Thus total latency reductions include avoided admission overhead. `model_time_s` starts after admission; the separate `measurement.admission.checked` events retain check durations. Neither diagnostic should silently replace the reported wall-time boundary.

Each `usage` field (`prompt_tokens`, `completion_tokens`, `total_tokens`, `cached_tokens`, `reasoning_tokens`) is:

```json
{"value": null, "known_sum": 123, "missing_calls": 1}
```

Here `value: null` means the complete sum is unavailable. `known_sum` is a diagnostic lower partial sum, not a substitute for measured total usage. For an actual no-model hit, all fields may be known zeros because no requests were dispatched. Provider cached/reasoning tokens remain subsets, not additional tokens to add to the total.

## Auditing rules

The analyzer checks exact planned position coverage, record uniqueness, actual input hashes, shared model/settings/source identities, raw call counts/usage, raw submitted task output and verifier events, and a fresh independent verifier verdict on each actual output. A success that cannot be independently reverified is rejected. A failed request stays in its sequence and all outcome denominators. A setup failure with no output is not assigned a fabricated output or score.

Before loading plugin manifests, the analyzer checks the public evaluation/control/plan files against the frozen dataset manifest's exact bytes and lengths. It hashes each current plugin source tree using the measurement runner's byte-framed source algorithm and compares it with every selected protocol. Every hashed plugin file, including the actual independent verifier implementation, enters the source manifest checked again before PDF generation. This prevents an edited verifier or evaluation input from silently validating historical results. Offline regression tests mutate temporary copies to verify rejection without changing the frozen experimental sources.

Missing requests are listed in diagnostic partial analysis. The normal analyzer rejects them, and the PDF builder refuses all partial analysis. Unplanned or duplicate records are not silently pooled. Two completed collections of the same model cannot be silently pooled. A distinct incomplete historical collection may coexist, identified by its collection path and protocol SHA and excluded from the completed denominator.

Task 0 is independently reread from raw app SSE/session records; its five-call outer-plus-inner boundary remains separate from the direct task-runner comparisons. The old November milestone data are not loaded by the comparison analyzer.

An interrupted second-model attempt may be supplied only as `--incomplete-probe-root`, not as a complete primary collection. The same actual-input, raw-call, usage and output audit runs on every observed request; its missing planned positions remain explicit. `incomplete_probes` stores the phase, original protocol, observed/planned/unexecuted counts, failures, calls, hits, requests and as-of ledger observations. These records are excluded from primary `requests`, `episodes`, `groups`, `figures` and the primary completeness condition. Differences between unsuccessful arms are not estimated as cache efficacy. A local admission rejection is separately identified from a provider/model error; a guard's apparent usage rollback is not automatically described as an exhausted dollar limit.

Ledger usage is a cumulative as-of observation, not a settled bill. Do not add earlier cumulative readings or separately calculated run deltas to the final key usage. A missing lower reading cannot be reconstructed from a guard error message.

The analyzer selects `final/evidence/recovery/accounting-v3-final.json` for the compatibility revision when present, otherwise the older final or midpoint snapshot, and hashes the selected source. The new record distinguishes a fresh direct-key reading from an older unavailable RUSH observation, which was not queried again. `accounting_observation` retains its observation time and both providers' actual availability and amounts. A later account snapshot supersedes the earlier probe-ledger figure for current cumulative reporting, without rewriting that ledger. An unavailable RUSH query remains unknown; the user's confirmed key limit is labeled as confirmation, not measured spend. No phase-delta sum or token-price estimate is represented as an invoice.

Archived infrastructure interruptions are independently audited from `interruption.json`, its listed file hashes, `state.json`, and model-start/finish events. They retain started/finished call counts, known partial token sums, missing-call counts and unknown full-attempt latency. They are additional execution overhead, outside the primary one-completed-result-per-position denominator. The primary collection preserves the resumed planned position and all previously completed records. `session_sensitivity` identifies the affected task/sequence, preserves its primary group, and separately aggregates matched pairs after excluding the documented session-crossing sequence. This is exported as `session-sensitivity.csv`; it does not change primary plots or raw timing fields. For coverage t2, the intended complete-data comparison is n=5 primary versus n=4 sensitivity.

## Derived outputs

`analysis.json` includes:

- `complete`, `missing_requests`, selected actual `models`, exact `protocols`.
- `task0`, `requests`, `request_count`, `success_count`, and all `failures`.
- `incomplete_probes`, with separate `incomplete-probe-requests.csv` when supplied; no rows enter primary statistics.
- `infrastructure_interruptions` and `session_sensitivity`, with independent archived overhead and a separate n=4 sensitivity table.
- `episodes`: one complete sequence per task/model/trial/arm, with sum wall time, token totals, success count and actual hits.
- `groups`: per-task/per-model/per-sequence-kind arm statistics, paired percentage reductions, and the number of pairs whose requests all succeeded in both arms.
- `request_roles`: cold/repeat/changed/changed-repeat diagnostics, never substituted for complete-sequence results.
- `sources`: SHA-256 and size of all primary source records used.
- `figures`: actual-data Matplotlib PNG/PDF files.

Statistics are `{n, missing, mean, sample_sd, min, max}`. A single control has `sample_sd: null`. A sequence token sum is null if any request's corresponding usage is unavailable. Paired reductions are computed within the same sequence as `100 * (baseline - modified) / baseline`, not as a cross-model difference. The report distinguishes their mean from a ratio of overall means.

## Report gate

`build_final_report.py` requires a complete analysis, rechecks all recorded source hashes, confirms the individual author/NetID, requires a real-data figure, and writes a separate `Project_Final_Report.pdf`. It never edits the milestone PDF or submits to Canvas. Its `build-result.json` stays marked `pending_render_and_visual_inspection` until the owner renders and reviews the actual generated pages.

The report uses the exact 0-9 requested structure, preserves platform model-availability limitations, reports failures and unknown usage, includes actual code/PR receipt URLs when supplied, and clearly describes historical validator-prompt limitations. No second model, publication success, or Canvas receipt is inferred from a prepared script or metadata placeholder.

## Prospective compatibility revision

The v3 protocol, uncached request records and verified-hit records carry the same `prompt_profile` (ID, exact suffix and SHA). For every actual uncached dispatch, the analyzer compares the stored prompt and transmitted system/user messages with the original task prompt plus that suffix exactly once. The profile is part of the cache identity. `compatibility_recovery` binds the four frozen implementation files, unchanged public data, five-task pilot, runtime/MCP preflights, sanitized old-submission diagnosis and independent audit. The pilot and old 32 positions are outside the new 210-position denominator. The final v3 gate requires the independent audit and latest account observation. Missing provider usage remains unknown, and failure-affected groups are not presented as unconditional efficiency gains.
