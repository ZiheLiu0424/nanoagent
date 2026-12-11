# Ordered RUSH batches and transparent interruption recovery

This operational layer does not change the frozen experiment, plan, model prompts, arms, or cache implementation. It calls the existing `comparison.py run --sequence <id>` interface in the exact order of `plan.json` and reuses that controller's validation functions. Completed request records remain in place and are skipped by the original controller. The launcher is not itself an experimental arm.

## Limits belong to a session

The observed current session limits were **200 model calls and 3,600 seconds**; a worker capability of 500 calls was not that session's allowance. Supply the actual limits and already-used calls for each new session. The launcher never reads a credential, `RUSH_REQUEST`, or the terminal environment to discover them. Use exclusive model activity in the session while it runs; its call accounting cannot detect another program spending the same session allowance.

For the current repeated sequence, six fresh task executions at three calls each produce an observed 18 calls, so eight such sequences would usually consume 144 calls. This is not a guaranteed bound. Before starting a sequence the launcher reserves **remaining request positions × configured `max_model_calls`**. With eight positions and an eight-call task limit, a completely fresh sequence has a 64-call upper bound. It rechecks after each completed sequence using recorded actual calls and retains eight calls of headroom by default. Larger actual consumption can therefore shorten a batch below eight sequences.

The default time guard requires 900 seconds remaining before beginning another sequence. It is a start guard, not a proof against an exceptionally long sequence: the frozen CLI exposes sequence boundaries, and its per-task timeout cannot make eight tasks atomic within every session deadline. The launcher does not kill a running sequence when its guard threshold is crossed. A session's own deadline can still leave a partial request; the tool stops rather than silently rerunning it.

Do not run this launcher concurrently with the existing all-sequences process. Its own lock prevents two copies of the launcher, but it cannot lock an already-running original controller that does not participate in that lock.

## Read-only plan

Use the actual paths in the restored VM workspace:

```sh
runtime-venv/bin/python final/tools/run_rush_batch.py plan \
  --dataset final/datasets --plugins plugins \
  --settings final/experiment/exploration.json \
  --output evidence/comparison/model_1-v2
```

The plan makes zero model calls. It verifies the existing frozen protocol against the controller files, dataset, settings, and plugin hashes, then runs the original prefix/cache checks. A currently active request appears partial; inspect it again only after the original process stops or finishes. Do not treat a mid-run copied checkpoint as a completed batch.

## One bounded batch

After inspecting the **new session's actual** allowance, replace the example values below as needed. The public session identifier is provenance, never an API key.

```sh
runtime-venv/bin/python final/tools/run_rush_batch.py run \
  --dataset final/datasets --plugins plugins \
  --settings final/experiment/exploration.json \
  --output evidence/comparison/model_1-v2 \
  --session-id PUBLIC_ATTEMPT_ID \
  --session-call-limit 200 --session-calls-used 0 \
  --session-seconds-left 3500 --sequence-limit 8
```

The output's `_batch_launcher/` contains an immutable-named receipt for each invocation: protocol hash, public session ID, initial actual allowance, each chosen sequence, reserved maximum calls, exit status, known call consumption, and stop reason. Unknown partial-call consumption stays explicitly unknown. Gateway accounting is authoritative for billing and may contain charges absent from an interrupted client's completed usage records.

The launcher stops at a safe completed-sequence boundary when its count/time guard is reached. End that shell normally, keep a host-side copy of the experiment evidence, and use the official supported shell resume interface:

```text
nanoagent harness plugin=pc-coverage-timeline harness=shell workspace=comp-480-580 resume=<ended_attempt_id>
```

At reviewed production commit `189454718dad10404b92147b52dc07b3e6a8e598`, `nanoagent/cli/harness.py` documents that `resume` starts a session from an ended shell session; `uploaded/resume.py` restores its locally retained workspace. It does not resume an interrupted Python call stack. Retention is bounded, so preserve the independent host evidence copy. Verify the new session's model, deadline, allowance, runtime imports/source hashes, and dependency paths before continuing. A new session ID is expected; the experiment's protocol and model identity must stay unchanged. Never report gateway counters as reset without checking the actual new session metadata.

## If the deadline interrupts a request

First stop all writers and preserve a byte-for-byte snapshot of the entire protocol directory, current cache files, terminal output, session metadata, gateway usage/charges, and any worker termination reason. Record hashes and timestamps before repair. Do not delete a request directory, change a failure to success, or copy only successful records while losing their failed predecessors.

Use the following ordered decisions, with a recovery ledger outside the frozen request records:

1. **`comparison.json` exists and passes the original validators.** This is a completed observation, even if it reports failure. Keep it and do not rerun it. Normal completed-prefix resume proceeds when the frozen controller permits it. An admission/budget failure is intentionally a global stop in that controller; `--sequence` must not bypass it.
2. **The final `one()` result exists but only the controller commit is missing.** Prefer recovering the already-completed observation over spending another model call. This requires an intact, parseable final `result.json` with the comparison arm/history metadata and measured wall time, intact model-call trace, actual independent verdict, frozen identities, and consistent cache state. A separate audited reconciliation may add only the missing static schedule fields and observed cache snapshot, then validate with the same frozen `verify_record`/`verify_measurements` checks. Preserve the original snapshot and a recovery sidecar containing source hashes and the exact reconciliation. Never manufacture missing latency, tokens, success, or a verifier outcome. The launcher deliberately does **not** perform this reconciliation automatically.
3. **Execution is genuinely incomplete.** Keep its original raw record as an infrastructure-interrupted attempt, including any in-flight call and unknown usage/charge. A retry is a new attempt of that one planned position, not a continuation of its Python stack. If needed, construct a separate continuation working copy of the same protocol containing the validated completed prefix; retain the original protocol snapshot and link the interrupted slot to its retry in the recovery ledger. Never rerun already-completed successful requests. Restore only a cache state consistent with the last committed prefix. If its saved hash no longer matches the current cache, use a matching archived snapshot or a separately audited reconstruction from **previously observed and independently reverified results**, never oracle outputs. Confirm the exact saved snapshot hash before continuing.

If the interrupted request has a completed admission-failure record, retaining it in the active tree correctly prevents all further dispatch. A continuation working copy must be an explicit, documented recovery operation that retains that record in the immutable interruption archive and links the new attempt; it is not a way to make the original failure disappear. No such operation is automated by this launcher.

For analysis, distinguish planned observations from execution attempts. Count and disclose every interruption/retry, known model call, and observed charge; missing cost is unknown, not zero. Report which paired sequences crossed a terminal boundary and any recovery-sensitive analysis. Do not silently substitute retry successes for original failures or mix infrastructure-interrupted latency with uninterrupted algorithm timing. Apply the same recovery rule to both arms without looking at which arm appears faster. The final report should state its primary treatment of these observations and include a sensitivity view for affected pairs.

## Validation scope

The launcher tests use fake child processes and synthetic progress only. They check original ordering, conservative call admission, completed-prefix skipping, partial-request rejection, and stopping on a failed child. Preparing and checking this tool makes no model calls. Actual continuation must still run in the properly authenticated official terminal.
