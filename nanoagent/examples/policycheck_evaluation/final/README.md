# PolicyCheck final project

Author: Zihe Liu. NetID: **zl237**. The author confirmed on 2026-12-11 that this is an individual project.

Final report deadline: **2026-12-15 23:59 America/Chicago**.

## Authoritative requirements

The final assignment supplied by the author requires a PDF with sections 0–9, including pre-improvement exploration of five tasks using different available models, deterministic validation, a specific efficiency hypothesis, varied data, numerical baseline comparisons with the same model, concrete harness changes, repeated measurements, per-task results, and a conclusion. Canvas receives only the report PDF. Code is submitted through a fork and upstream PR; a separately delivered code ZIP is permitted if that workflow does not work.

The source text is preserved in `requirements-source.txt`. The repository's general student guide is supplementary; where its instructions differ, the supplied final assignment takes precedence.

## Evidence boundaries

- The five milestone plugins and their published version 0.1.0 remain unchanged.
- November milestone evidence remains under `../artifacts/`. It is historical evidence, not a newly executed final experiment.
- There are five historical single-model successful runs, one per task. These do not establish multi-model performance, stability across repeated trials, or an efficiency improvement.
- Any new experiment must retain actual prompts, inputs, model identifiers and settings, output, independent verifier verdict, cached/input/output token measurements, wall-clock latency, and failures.
- Missing provider measurements are recorded as unavailable, never invented as zero. Provider prompt caching and our proposed application-level result reuse are different mechanisms.

## Execution order

1. Restore RUSH access; verify the installed app against the official latest release and identify the available model options.
2. Run and preserve Task 0 using the unchanged harness on all five tasks and multiple available models, before implementing an improvement.
3. Freeze the hypothesis and experimental protocol informed by exploration. A candidate is safe cross-request reuse of deterministic, independently verified results; this is not a claim that earlier runs repeated their tool calls.
4. Implement a switchable harness change with explicit scope, invalidation and corruption controls.
5. Run paired baseline/modified conditions with identical task inputs, model/version, settings and tool access. Include cold/unique, repeated and changed inputs, and repeat trials.
6. Build tables and the main plot from retained records, report uncertainties and limitations, and produce and visually inspect the final English PDF.
7. Prepare the fork/PR and reproducible code delivery, and verify their actual status separately from Canvas submission.

## Current checkpoint (2026-12-11)

- Zihe Liu, NetID zl237, individual project.
- Current RUSH desktop release and authenticated account verified; official CLI login refreshed.
- RUSH advertises one actual model: deepseek/deepseek-v4-flash-0731.
- All five fresh Task 0 app runs passed before the history implementation; raw evidence is under evidence/task0-app.
- Exact-input verified history, matched dataset and measurement CLI are implemented with offline safety tests.
- Complete current NanoAgent source is installed in the RUSH Harness terminal. All five independent input verifiers pass its isolated-child preflight. A real baseline pilot passed with three model calls.
- Formal paired comparisons and the final report are not yet complete. Pilot evidence is excluded from primary results.
- The GitHub fork https://github.com/ZiheLiu0424/nanoagent and upstream draft PR https://github.com/RUSH-LAB/nanoagent/pull/62 exist. The PR contributes the reusable history module and standalone safety tests; the complete experiment and report are delivered separately as a reproducibility bundle. Final evaluation figures and review-ready status will be updated after the real collection is complete.
- The separate final environment installed successfully from the declared source pins. Its complete offline suite passed 163 tests, and lint passed. The generated `uv.lock` records this reproduction environment; it is not a retroactive lock of historical experiment dependencies.

## Authorized second model

The author approved an independent OpenRouter supplementary model, with combined API expenditure capped at USD 1. The dedicated direct-provider key must have a non-resetting USD 0.50 limit, and the original RUSH key is to be reduced to USD 0.50. Credentials are entered locally, never in report/code/chat. Direct-provider results will carry their actual environment and will not be represented as pre-improvement RUSH app observations.
