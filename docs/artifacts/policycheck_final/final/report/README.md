# Final analysis and report pipeline

No final PDF is generated until the experiment owner confirms that the evidence is complete and frozen. The milestone report remains unchanged.

The code is prepared for actual `comparison.py` evidence, not expected outputs. The analyzer checks the selected model slot against the frozen experiment plan, requires both arms and every request, checks raw inputs/model calls/task event outputs/verdicts, and reruns the original independent task verifier on actual outputs. It rejects duplicate or unplanned records and keeps failed requests in all denominators. Usage fields with missing provider measurements stay unknown.

Run after the owner supplies the real completed comparison directory:

```bash
final/.venv/bin/python final/tools/analyze_results.py \
  --comparison-root final/evidence/ACTUAL_COMPLETED_RUN
final/.venv/bin/python final/tools/build_final_report.py
```

Use another `--comparison-root` only for an independently completed collection from a different real model. Duplicate completed collections of the same model are rejected rather than silently pooled. A distinct old incomplete collection may coexist under its collection path and protocol SHA; it never enters the new completed denominator. The analyzer evaluates completeness only for genuinely selected model slots; the planned second slot is not invented as a result. `--allow-partial --no-plots` permits diagnostic analysis of an unfinished collection, but the final PDF builder refuses incomplete analysis.

The original second-model attempt stopped early and must use `--incomplete-probe-root final/evidence/comparison/model_2-v2`. This audits all observed requests against its original 210-position plan, reports unexecuted positions, retains failures and cost-ledger observations, and writes a separate `incomplete-probe-requests.csv`. It never enters primary plots, primary aggregates or their completeness condition. The retained 32 positions are a reliability/compatibility probe, not a successful second-model five-task comparison. The new compatibility collection `model_2-v3` completes all 210 positions separately, with 172 successes and 38 retained failures. To reproduce both complete comparisons and the historical probe, use:

```sh
final/.venv/bin/python final/tools/analyze_results.py \
  --comparison-root final/evidence/comparison/model_1-v2 \
  --comparison-root final/evidence/comparison/model_2-v3 \
  --supplementary-root final/evidence/supplementary/model_2-v2 \
  --incomplete-probe-root final/evidence/comparison/model_2-v2
```

Use `--supplementary-root <actual-baseline-result-directory>` for later direct-provider baseline exploration. It is read from real input/model-call/task-output records and explicitly labeled post-implementation supplementary evidence. It never replaces the pre-improvement RUSH app table. Every protocol and request should retain the same `execution_environment` string (for example `rush_harness_terminal` or `local_direct_openrouter`); pooling across environments is rejected. The report does not attribute cross-environment latency differences to the improvement.

Direct-provider `wall_s` includes the GET `/key` budget-admission request before each actual model dispatch. Both arms use the same guard when they dispatch a model. Verified history hits dispatch no model and skip this admission check; saved wall time therefore includes avoided budget-check overhead, not solely avoided model inference. The separate `model_time_s` diagnostic excludes admission, and individual admission durations remain in `measurement.admission.checked` events.

For the compatibility revision, account reporting prefers `final/evidence/recovery/accounting-v3-final.json`; otherwise it uses the actual older final snapshot or retained midpoint observation. The new snapshot explicitly records that RUSH was not queried again. Its as-of cumulative direct usage is displayed separately from RUSH's availability/unknown amount. The earlier probe cost ledger remains unchanged and is called only that ledger's last observation, not the latest account-wide amount. The report never adds stage deltas to a cumulative reading or converts token counts into an invoice.

`project.json` supplies confirmed authorship, actual code/PR delivery URLs, pilot limitations and retained final review prompts. It separately records `pull_request_status`, `pull_request_scope`, `reproduction_url` and `reproduction_status`. PR 62 covers the core harness examples; it does not itself contain the complete dataset/evidence/report package. A null reproduction URL is deliberate and must be updated only from a real release/upload receipt. The original validator-creation prompts were not preserved, so the report discloses this and distinguishes the retained final review prompt from an invented historical record.

The analyzer also reads archived infrastructure interruptions under `final/evidence/interruptions` (override with `--interruption-root`). It verifies archive hashes and actual model-start/finish events. The first RUSH interruption adds two known model-call starts and one returned usage record; unfinished usage remains unknown. This overhead is disclosed separately from the primary one-result-per-planned-position comparison. The one-hour timeout explanation is an inference from the configured 3,600,000 ms limit and session age, not a retained server verdict. A later session retried only the unfinished position. Coverage t2 therefore spans sessions; `session-sensitivity.csv` and the PDF retain the primary five-trial result and separately report four-trial paired time/token reductions with that pair excluded. Primary trial data and figures are never silently deleted or replaced.

The data-driven outputs are:

- `analysis/analysis.json`: complete evidence audit, actual requests, episode aggregates, per-task/model summaries, paired reductions, failures and source hashes.
- `analysis/requests.csv`, `episodes.csv`, `task0.csv`, and `failures.csv` when nonempty.
- `analysis/main-comparison-<model-hash>.png` and `.pdf`: standalone Matplotlib charts from actual full-sequence measurements.
- `Project_Final_Report.pdf`: English sections 0-9, NetID `zl237`, Task 0 table, fair baseline comparison, per-task discussion, limitations and reproducibility appendices.
- `build-result.json`: page count, byte count and SHA-256; it explicitly remains pending visual layout review until all pages are rendered and inspected.

Analysis requires the project's NanoAgent dependency for independent re-verification. `requirements.txt` records plotting/PDF dependencies. Five matched trials rotate three input families; reported sample SD therefore combines fixture variation and runtime variation, not solely repeated identical-input noise. The zero-repeat control has n=1 per task/model/arm and is never given a fabricated error bar. The report treats provider prompt-cache tokens and application result-cache hits as separate concepts.

After generation, render every page and inspect page boundaries, tables, the actual-data figure and exact prompt appendices. Only then may the PDF be described as final and visually verified. Neither report generation nor a PR receipt establishes Canvas submission.

The report body follows rubric 0-9 and keeps the main numerical comparison, five task-specific discussions for each model and session sensitivity visible. Full validator-review/evaluation prompts are in Appendix B; interruption/recovery details, dependency provenance, pilots and as-of accounting are in Appendix E; detailed incomplete second-model diagnostics are in Appendix F. The body retains all 38 failures in the new Gemini collection, including two failed ledger cold controls, and a separate explanation of the original 32-position interruption. Both v3 arms share the same compatibility prompt; cross-model prompt and runtime differences are explicitly disclosed. The finished PDF is local for Canvas; public delivery is the separate code/evidence ZIP and does not imply public hosting of the report PDF.
