# Reproducible final-project dataset

These files contain generated synthetic inputs and independently checked answers, not model results. The generator makes no model calls and implements no efficiency modification. The seed is **237**.

From the project root, regenerate with the existing frozen environment:

```bash
.venv/bin/python final/tools/build_dataset.py
.venv/bin/python -m pytest -q final/tests/test_datasets.py
```

The normal project dependency setup (`uv sync --frozen`) supplies NanoAgent and the deterministic verifier helpers when reproducing on another machine. The generator uses the unchanged five plugin directories under `plugins/`.

| File | Contents | Permitted use |
|---|---|---|
| `development.jsonl` | One distinct small exploration input per task; 5 inputs | Task 0 on each selected model before improving the harness |
| `evaluation.jsonl` | Five paired A/A' fixtures per task; 50 distinct inputs | Matched baseline/modified comparisons |
| `controls.jsonl` | One fresh large input per task; 5 inputs | Separate zero-repeat cold-path control |
| `plan.json` | Model slots, five trials, sequence IDs and arm order | Measurement orchestration only |
| `oracle/answers.jsonl` | Expected structured answers keyed by case and input hash | Offline correctness checking only |
| `oracle/safety-controls.jsonl` | 15 malformed-input, invalid-semantic-input and forged-output controls | Deterministic safety tests only |
| `oracle/verification.json` | Actual official verifier results for generated cases and negative controls | Audit and report evidence |
| `manifest.json` | Counts, content hashes, generator hash and unchanged plugin-source hashes | Reproducibility and integrity checks |

Only a public case row's **`arguments`** is the task input sent to the model. Do not send the answer, oracle path/content, planned cache outcome, verification result or expected correctness label. `expected_cents` inside ledger input is a legitimate task input from the published schema, not a leaked answer.

All **60 unique inputs** pass strict contract construction and the official `verify_input` entry point. Every separate oracle answer passes the official `verify_task` entry point. The official helper checks deterministic repeatability in a fresh process; the generator does not import any compute-tool implementation to produce its answers. Its oracle calculations are also cross-checked against all 19 retained hand-calculated milestone fixtures in the test suite. The three structural/size families are:

| Task | Small | Medium | Large | A → A' change |
|---|---|---|---|---|
| Coverage | One policy with two dated versions plus missing coverage | Two policies and conflicting endorsements | Four policies, conflicting endorsements and overlapping versions | Move the first event across the exact July 1 version boundary |
| Allocation | One one-line health claim at a rounding boundary | Two three-line health/auto claims | Four six-line claims, with a capped claim | Increase one allowed amount by one cent |
| Ledger | One claim with an exact retransmission and future payment | Two claims with a full reversal | Four claims with reversals and equal-value distinct events | Advance the inclusive cutoff to admit future payments |
| Evidence | One document and two exact-value/Unicode facts | Two documents, extra pages and source conflicts | Three documents, source conflicts and missing-page facts | Change only a referenced source value, retaining the old quote |
| Recheck | Three-node chain | Diamond with tail and disconnected node | Ten-node branching DAG, missing cache and separate component | Change the affected external field from payments to policy |

The five trial families rotate **small, medium, large, small, medium**, with distinct identifiers and seeded values. Development, evaluation and control input hashes are disjoint. The source changes in all **25 A/A' pairs** are checked to change both the input hash and the correct output.

For each task, model and trial, the matched trace is **A, A, A', A'**. This contains two cold/miss-eligible requests and two exact repeats, for a declared 50% repeat workload. Both arms execute the same trace and include initial computation in total tokens and latency. Reset application-level caches before every trial/sequence/model; never preload expected answers. The planned arm order alternates by trial. Model slots are deliberately unresolved until exact available model IDs and settings are selected and frozen by the experiment runner.

The default plan has **200 matched request positions per arm**, plus **10 zero-repeat controls per arm**, or **420 request evaluations** across both arms. Task 0 adds 10 task-model positions, separate from the comparison. Request evaluations are not the same as provider model calls: one uncached NanoAgent task may make multiple calls, while an eligible result reuse may make none. The generator does not predict actual provider charges or claim these planned runs have occurred.

The zero-repeat control is one fresh request per task/model/arm, so it diagnoses cold-path overhead but is **not** a repeated-trial stability estimate. The five matched trials support descriptive variability reporting; the small synthetic dataset does not establish real insurance reliability or general agentic efficiency.

The 15 negative controls comprise five schema-malformed inputs, five semantically invalid typed inputs, and five forged but typed outputs. They are excluded from normal model-success denominators. Unexpected verifier exceptions are not counted as correct rejections. A correct task output may contain `missing`, `source_conflict`, or another domain finding; these findings are not execution failures when the independent verifier accepts the complete result.
