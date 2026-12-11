# Dataset and evidence audit for the final project

This document records a read-only audit of the five published PolicyCheck plugins and their retained milestone evidence. It proposes evaluation cases; proposed cases and measurements below are **not completed experiments**. No model was called and no plugin, verifier, cache, or harness implementation was changed during this audit. The confirmed individual team member is Zihe Liu, NetID `zl237`.

## What the retained evidence establishes

The historical local evidence contains 282 passing tests, 19 local MCP executions, and 320 rejected output corruptions. The per-plugin counts are:

| Plugin | Tests | Local executions | Rejected corruptions |
|---|---:|---:|---:|
| pc-coverage-timeline | 53 | 3 | 62 |
| pc-claim-allocation | 56 | 3 | 65 |
| pc-payment-ledger | 50 | 4 | 59 |
| pc-evidence-audit | 50 | 4 | 81 |
| pc-recheck-planner | 73 | 5 | 53 |

These are historical results read from `artifacts/evidence/<plugin>/summary.json`, not newly rerun tests. The corruption records distinguish missing output, contract rejection, and semantic-verifier rejection. `scripts/validate_all.py` deliberately treats unexpected verifier exceptions as test failures, not successful rejections.

Five retained live RUSH sessions each ran one primary agent task on one synthetic input using `deepseek/deepseek-v4-flash-0731`, on November 6, 2026 (America/Chicago). Each had two outer app-model calls and three inner task-model calls. Each returned a valid independent verdict and an output matching the recorded output. This audit reread the raw session tool outputs and confirmed these five matches; it did not rely only on the summary's `passed` boolean.

`historical-task0.csv` is derived from those raw SSE completion records, cross-checked against raw sessions and the saved verification records. It is labeled `historical_single_model` and `include_in_final_comparison=false`. The table may be cited as historical app exploration, but it does not fulfill the new multiple-model exploration requirement by itself.

The token fields use the final SSE `agent/run.completed.data.metrics.usage`, which includes outer and inner model calls. The sums of the individual model-call records are checked against those totals. Persisted `turn.metrics.usage` contains only the outer app calls and must not be substituted. `cached_tokens` means provider prompt-cache tokens; it is a subset of input tokens and is unrelated to a proposed result-cache hit. Latency uses `data.metrics.duration_s`, the full outer app run including nested task execution, checked against the saved turn duration. Do not add inner duration again. This excludes browser interaction and network time before the runner starts.

Historical costs are runtime-reported estimates, not provider invoices. The runtime total was $0.00306460, while the separately observed OpenRouter UI aggregate was $0.00601. Do not merge these two measurements or use the provider UI aggregate as per-task cost. Retained `session.calls[].cost` may be zero because the platform marked desktop execution local; this does not mean requests were free.

## What the old evidence does not establish

- It provides no changed-harness versus baseline comparison, no multiple-model comparison, and no repeated-trial variability estimate.
- One tiny synthetic input per task is functional integration evidence, not a broad benchmark of autonomous reasoning.
- The five historical sessions each invoked the main task exactly once and its compute tool once. They do **not** establish that the model repeatedly performed the same validation within a run.
- The recheck-planner task's input `cached` flags describe a simulated dependency-planning problem. They are not evidence of an actual harness cache.
- The historical `CONTRACT.md` describes an earlier proposed 600-case research benchmark. The milestone README explicitly says it was not implemented or evaluated; it must not be presented as existing final-project evidence.
- Historical prompts must not be reconstructed and represented as exact original development prompts. Retain current development/evaluation prompts as actual artifacts and label any proposed prompt as proposed.
- Passing 282 examples and 320 output mutations is not an exhaustive proof over all supported inputs. Claims should be limited to specified finite-domain semantics, independently rederived rules, and the cases actually tested.

## Suitable hypothesis and scope

The five existing compute tools and verifiers operate only on the typed JSON input; their `workspace` argument is not used to read external mutable state. Their supported scope is deliberately narrow: synthetic insurance arithmetic, temporal selection, ledger accounting, exact `key=value` provenance, and finite DAG invalidation. There is no OCR, arbitrary language interpretation, real insurance adjudication, or hidden live data lookup.

A defensible hypothesis is: **reusing a previously verified result for an identical pure task request reduces model tokens and end-to-end latency on workloads with repeated requests, while unchanged deterministic validation preserves correctness.** This is cross-request reuse, not an asserted observation of in-run repeated model validation. The claim must be conditional on the repeat rate; novel requests should be reported separately and may incur overhead.

Prefer validating input before lookup and rerunning the independent deterministic output verifier on a candidate cache hit. That saves model and compute-tool work without treating a stored `valid=true` bit as authority. Describe the method as verified-result reuse, not as eliminating all validation. For these five tasks the output verifiers rederive every output field independently of the compute implementation; a fresh check can therefore reject altered or stale output.

## Proposed balanced comparison protocol

Complete the rubric's Task 0 exploration on the unmodified app before implementing the improvement. Use at least two genuinely available model IDs and retain unsuccessful runs as well as successes. Record task, exact model/version, complete request input, provider cached/input/output tokens, execution outcome, failure stage and reason, and latency for every task-model combination.

For the final comparison, hold the exact model/version, prompt, model settings, inputs, runtime, timeout, retry policy, verifier, and concurrency fixed between arms. Run the same original task runner with the feature explicitly disabled and enabled. Do not replace the disabled arm with a mock, a different model, the `-local` tool-only runner, or a hand-constructed answer.

Use a predeclared sequence `A, A, A', A'` for each task, where `A'` is a valid one-field or one-structure change that changes the correct output. This gives one initial request, one exact repeat, one changed request, and one repeat of the changed request: a transparent 50% repeat workload. Include all four requests in total metrics so cache warm-up is paid for. Reset the cache before every independent trial and do not prepopulate it with historical outputs or expected answers. Use at least three independent trials and alternate or randomize arm order within matched trials. Keep request order within each sequence identical. Record model-provider prompt caching separately instead of attributing its effects to the proposed cache.

At a minimum, five tasks × two models × two arms × three trials × four requests yields 240 evaluated request positions. This is a proposed design, not an approved spending estimate or completed result. It contains 120 disabled-arm requests and at most 60 enabled-arm cache misses when all eligible requests succeed. A stronger design adds multiple independent fixture families per task; the budget and time tradeoff should be declared before observing comparisons. A 0%-repeat control should additionally measure cold-path overhead, and reporting success/failure and latency by request type prevents the aggregate from hiding regressions.

Do not give any arm the expected output in its prompt. Use semantic verifier success as the main correctness criterion: for example, the recheck verifier accepts different valid topological orders, so raw JSON equality is not the general correctness definition. Preserve a separate exact-output check only for those fixed examples whose output is uniquely ordered by the contract.

Primary metrics: total provider input plus output tokens per complete sequence; end-to-end sequence latency; independent-verifier success rate. Report provider cached tokens, request count, result-cache hit/miss/rejection count, and per-request latency as diagnostic measurements. Report per-task and per-model distributions with the small trial count explicit; avoid significance or generalization claims unsupported by the sample size.

## Proposed task variation matrix

| Task | Existing reusable fixture families | Valid change that must miss cache | Invalid-input and boundary controls |
|---|---|---|---|
| Coverage timeline | Version transition, missing coverage, contradictory active endorsements, overlapping base versions | Move an event across an effective-date boundary or change an active endorsement value; ensure the expected resolution actually differs | Invalid Gregorian date; duplicate source ID; end before start; inclusive start/exclusive end; same-value simultaneous overrides |
| Claim allocation | Health cap, auto deductible, half-up rounding, exhausted deductible, zero allowed amount/cap | Change allowed cents or deductible usage by an amount that changes at least one output component; avoid a fully saturated cap masking the test | Boolean/float cents; allowed exceeds billed; duplicate claim/line; 0 and 10000 basis points; one-cent half-up boundary; supported maximum amounts |
| Payment ledger | Exact duplicate event, future event, full reversal, equal amounts with distinct IDs, empty ledger | Move `as_of` across a future event or change a consistent payment amount | Same ID with conflicting data; nonexistent/partial/double reversal; chronology error; cutoff-day inclusion; zero claims; two equal-value distinct payments |
| Evidence audit | Eight provenance outcomes, conflicting source values, Unicode, empty value, embedded equals sign, empty evidence | Alter the referenced source line while keeping the previous quote, or change a fact value | Duplicate document/page/fact ID; malformed key; invalid page type; exact line matching; Unicode normalization differences; missing document and page |
| Recheck planner | Payment-only change, diamond graph, missing cache, empty graph, unchanged cached graph | Change `changed_fields`, a node's simulated `cached` flag, or a dependency edge so the minimal rerun set changes | Cycle; self-edge; unknown dependency; duplicate ID; disconnected nodes; 200-node chain; alternative valid topological orders |

Create varied identifiers, money magnitudes, dates, document sizes and DAG shapes without exceeding the contracts. Avoid using only renamed copies as independent structural diversity. Keep development and final fixture IDs separate, freeze a seed and manifest before final comparison, and retain the input hashes. Output mutations and malformed-input controls belong in deterministic safety testing and should not inflate LLM task-success denominators.

## Cache safety conditions and negative controls

1. **No invalid-input bypass.** Validate strict typed input and semantic limits before attempting reuse. An invalid request must not be repaired silently, truncated, or treated as a valid hit.
2. **Complete identity.** Key by task identity, canonical complete input, plugin/contract/verifier/source version, and the evaluation's model/settings namespace. The model namespace prevents cross-model reuse from contaminating same-model comparisons. Any referenced mutable workspace content must be fingerprinted or the task must be ineligible; these five audited tools are pure.
3. **Safe canonicalization.** Canonicalize object-key order while preserving array order and exact strings. Do not collapse booleans into integers, ignore fields, normalize source quotes, or conflate Unicode forms. Reject non-JSON numbers. Avoid an ID-only key.
4. **Success-only insertion.** Store only completed, well-typed, independently verified results. A timeout, tool exception, malformed output, failed verifier, or partial execution must never become a reusable success.
5. **No trusted stored verdict.** On a candidate hit, check current input and cached output again with the independent verifier. Mutating a money field, event-accounting list, evidence status, or recheck plan in the cache must cause rejection and a recorded miss/error, not a pass.
6. **Version invalidation.** A changed tool implementation, verifier, contract, or dependency fingerprint must not reuse an older result even if a human version label was forgotten. Changed model or settings should use a separate namespace for fair experiments.
7. **Isolation and integrity.** Separate plugins, trials, models, and evaluation arms. Atomic writes, bounded entries, malformed-file handling and concurrent access must fail safely. Test false hash/key collisions or an entry copied under the wrong key; do not claim SHA-256 makes such implementation mistakes impossible.
8. **Observable outcomes.** Record why an entry was missed or rejected, the actual compute/model call count, and the post-hit verifier verdict. A cache-hit label alone is not evidence that no model call occurred.

Useful paired controls are: exact repeat (eligible hit), key-order-only JSON change (same canonical input), one-cent change (miss), source-text-only change (miss), same argument under a different task (miss), model/settings change (separate namespace), package/verifier change (miss), missing output (never stored), stored `valid=true` plus forged output (reject), and a legal alternative DAG order (accept semantically).

## Validator rationale and remaining limits

Coverage independently recomputes Gregorian validity, active intervals, base uniqueness and all overrides. Allocation uses independent Decimal half-up arithmetic to compare every monetary component and conservation. Ledger reconstructs sets of included/excluded/duplicate/reversed events instead of the tool's running sum. Evidence rebuilds provenance from exact source lines with regex parsing. Recheck computes a least fixed point and validates a legal execution order, independently of the tool's queue algorithm.

This independence reduces shared-implementation risk but cannot prove absence of shared-specification mistakes. Hand-calculated fixtures, boundary tests, semantic mutations, and cache negative controls supply additional evidence. The final report should say which cases were tested and precisely delimit the contract, rather than promise universal corner-case coverage beyond that scope.
