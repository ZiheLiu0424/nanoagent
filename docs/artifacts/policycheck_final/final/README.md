# PolicyCheck final project

Author: **Zihe Liu**. NetID: **zl237**. Individual COMP 480/580 project.
Final report deadline: **December 15, 2026, 11:59 p.m. America/Chicago**.

## Deliverables and requirements

`requirements-source.txt` preserves the user's supplied assignment. The final English report follows sections 0–9. **Only the report PDF goes to Canvas.** The code contribution uses the fork and upstream PR workflow; the public code/evidence archive also contains the Makefile, installation instructions, raw evidence and main-plot generator. Creating these files does not establish a Canvas submission.

- Complete evaluation source: https://github.com/ZiheLiu0424/nanoagent/tree/codex/policycheck-final-evaluation/docs/artifacts/policycheck_final
- Core history example PR: https://github.com/RUSH-LAB/nanoagent/pull/62
- Delivery metadata at the time this source/evidence snapshot was packaged: `report/project.json`. The later confirmed publication receipt and updated report metadata are retained in the local full bundle; use the PR link above for its live review status.
- Reproduction commands and runtime limitations: `REPRODUCING.md`.
- Archive selection, integrity and fresh-extraction checks: `tools/PACKAGING.md`.

The PR contributes an opt-in research example, with 49 standalone safety tests. It is not a rebuilt RUSH desktop feature. Complete task plugins, evaluation code, dataset and evidence are delivered separately. The five published milestone plugins remain unchanged at version 0.1.0.

## Completed primary experiment

The unchanged NanoAgent task runner and a verified-result history wrapper were compared using the same actual RUSH model, `deepseek/deepseek-v4-flash-0731`, task inputs and model settings. The frozen protocol and four measurement/implementation files are preserved in `evidence/source-freeze-v2.json` and the primary collection's `protocol.json`.

The primary collection at `evidence/comparison/model_1-v2` contains **210 completed positions, 210 accepted outputs, 480 actual model calls and 50 independently reverified history hits**. It includes 25 paired four-request sequences (five tasks × five trials), plus one cold control per task and arm. Each matched sequence is A, A, A', A': initial and changed-input computation are included, and the cache starts empty. The 50% repeat rate is a declared synthetic workload, not an observed real-world rate. The five-task paired token reductions are approximately 50%; cold controls and timing variability are reported separately.

Five fresh pre-improvement app runs are retained under `evidence/task0-app`. The observed RUSH workspace exposed one actual model. Those app measurements include outer routing and inner task agents and are not pooled with the later task-runner comparison.

## Supplementary evidence and limitations

A later, separately authorized `google/gemini-2.5-flash-lite` exploration used the independent OpenRouter environment on all five tasks. Its paired attempt stopped after **32 of 210 planned positions**, with no accepted task outputs or history hits. Retained failures include empty API responses, missing submissions and a local usage-rollback admission stop. This is an incomplete compatibility/reliability probe, not a second completed efficacy comparison or a second pre-improvement app model.

Session 01 interrupted one unfinished primary position; its raw events and known partial usage remain archived separately. Only that unfinished position was retried. Coverage trial t2 crosses sessions, so the report retains the primary n=5 results and a separate n=4 sensitivity analysis. Later session transitions occur at complete paired-sequence boundaries. Source/model/settings continuity is documented without claiming that all older transitive dependencies were byte-identical.

Unknown provider usage and costs remain unavailable, never zero. Provider prompt-cache tokens differ from application-level verified-result hits. Pilot/setup and initial instrumentation failures are retained outside the repaired v2 primary denominator. Final cumulative account observations are in `evidence/accounting-final.json`; they are not summed with earlier lagging readings or CLI session charges.

## Reproduce without paid model calls

From the delivered project root, install the pinned environment and run:

```sh
make -C final install
make -C final test
make -C final report \
  PRIMARY_RUN=final/evidence/comparison/model_1-v2 \
  SUPPLEMENTARY_RUN=final/evidence/supplementary/model_2-v2 \
  INCOMPLETE_PROBE=final/evidence/comparison/model_2-v2
```

The code-only branch contains the bounded fixtures needed for offline tests. Download the complete public evidence bundle before regenerating all report results. Makefile targets never read model credentials or dispatch model calls. The analyzer checks complete primary coverage, raw call and usage records, unchanged input/plugin sources and fresh deterministic verdicts. The report builder checks all recorded source hashes again. New model collection requires separately authorized credentials and budget settings.

The public archive excludes the final report PDF, private credentials, dependency environments and the full third-party runtime. The local full archive additionally contains the final PDF, its visual-review receipt and publication receipt. The separately pinned reproduction lockfile does not retroactively describe every historical experiment dependency.
