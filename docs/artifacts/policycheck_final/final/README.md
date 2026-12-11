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

## Completed second-model compatibility comparison

The new `evidence/comparison/model_2-v3` collection contains **210 completed positions, 172 successfully completed and verified requests, 38 failures, 483 actual model calls and 41 independently reverified history hits**. Each arm succeeds on 86/105 positions. Both arms use the same explicit required-field and post-submit completion instruction; the history library remains byte-identical. The matched workload and ten cold controls are unchanged. The failed positions remain in the denominator: 24 missing submissions, 12 empty-response API failures and two rejected integer-cent ledger outputs. These results do not establish universal gains at equal task success.

The five-task pilot passed before the v3 source freeze, but is separate from the formal denominator and cannot guarantee success on more varied inputs. The budget guard preserves prior usage and the USD 0.50 cap, retrying only read-only accounting observations. See `recovery/README.md` and `evidence/recovery/independent-audit-v3.json`. The RUSH and Gemini comparisons are analyzed separately within their own prompt/runtime conditions; the old 32 records are not spliced into the new 210.

## Supplementary evidence and limitations

A later, separately authorized `google/gemini-2.5-flash-lite` exploration used the independent OpenRouter environment on all five tasks. Its paired attempt stopped after **32 of 210 planned positions**, with no successfully completed and verified requests or history hits. Retained failures include empty API responses, missing submissions and a local usage-rollback admission stop. This is an incomplete compatibility/reliability probe, not a second completed efficacy comparison or a second pre-improvement app model. A later offline diagnosis found 19 valid submitted structures whose requests failed on the extra post-submit model turn before the original runner could complete verification. Those post-hoc findings do not change the original outcomes. The separately versioned compatibility experiment is described in `recovery/README.md`; its new collection must remain distinct from this original probe.

Session 01 interrupted one unfinished primary position; its raw events and known partial usage remain archived separately. Only that unfinished position was retried. Coverage trial t2 crosses sessions, so the report retains the primary n=5 results and a separate n=4 sensitivity analysis. Later session transitions occur at complete paired-sequence boundaries. Source/model/settings continuity is documented without claiming that all older transitive dependencies were byte-identical.

Unknown provider usage and costs remain unavailable, never zero. Provider prompt-cache tokens differ from application-level verified-result hits. Pilot/setup and initial instrumentation failures are retained outside the repaired v2 primary denominator. The latest direct-key cumulative observation is in `evidence/recovery/accounting-v3-final.json`, with earlier observations preserved; they are not summed with earlier lagging readings or CLI session charges.

## Reproduce without paid model calls

From the delivered project root, install the pinned environment and run:

```sh
make -C final install
make -C final test
make -C final report \
  PRIMARY_RUN=final/evidence/comparison/model_1-v2 \
  SECONDARY_RUN=final/evidence/comparison/model_2-v3 \
  SUPPLEMENTARY_RUN=final/evidence/supplementary/model_2-v2 \
  INCOMPLETE_PROBE=final/evidence/comparison/model_2-v2
```

The code-only branch contains the bounded fixtures needed for offline tests. Download the complete public evidence bundle before regenerating all report results. Makefile targets never read model credentials or dispatch model calls. The analyzer checks complete primary coverage, raw call and usage records, unchanged input/plugin sources and fresh deterministic verdicts. The report builder checks all recorded source hashes again. New model collection requires separately authorized credentials and budget settings.

The public archive excludes the final report PDF, private credentials, dependency environments and the full third-party runtime. The local full archive additionally contains the final PDF, its visual-review receipt and publication receipt. The separately pinned reproduction lockfile does not retroactively describe every historical experiment dependency.
