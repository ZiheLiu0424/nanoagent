# Baseline measurement and verified-history comparison

This directory contains the baseline measurement client for the five original **main agent tasks**, the opt-in `history.py` library, and the paired `comparison.py` controller. The baseline itself has no history improvement. Preparing or testing these clients is not a real-model experimental result. Official RUSH results come from `run` inside an authenticated RUSH Harness terminal; separately authorized direct-provider results are explicitly labeled with their actual environment. Both remain separate from local stub tests.

`baseline.py` imports the installed NanoAgent `Agent`, `Model`, and `run_task`. It preserves the task's original system/user prompts, tools, submit mechanism, and final independent `verify_task` verdict. It adds observations and declared limits only; it has no expected-answer loader, hidden reference result, fallback model, retry, cache, or alternate tool-only task. Each attempt creates a new agent, model client, plugin process, and workspace.

## Inputs and frozen settings

`exploration.json` contains five trials for each of the five tasks. Its clean input files were extracted from the `arguments` field of the corresponding historical `artifacts/evidence/<plugin>/run-0.json`. No historical output, expected result, local-task name, or prior verdict is copied. These are previously known exploration cases, not a held-out accuracy benchmark. Broader comparison data must be described separately.

| Setting | Value |
|---|---:|
| Temperature | 0 |
| Maximum output tokens per model request | 16,384 |
| Agent maximum steps | 8 |
| Maximum attempted model calls | 8 |
| Agent token limit | 100,000 |
| Model request timeout | 180 seconds |
| Plugin/tool timeout | 120 seconds |
| Whole task timeout | 600 seconds |
| Model SDK retries | 0 |

The agent token limit is checked by the original agent and can be exceeded by its last request. The client does not calculate or enforce a dollar budget. RUSH's gateway owns its additional limits and actual charge accounting. Runs are sequential. A setup or model-request failure stops a batch; verifier failures, missing submissions, and task timeouts remain in its results and do not silently disappear.

## Runtime preparation

Begin with the official RUSH terminal's CLI export using `python /harness/rush.py cli nanoagent`; its returned distribution directory is runtime-specific and must not be assumed stable. The audited export was slim and lacked the plugin runtime, so the actual experiment installed the complete current official NanoAgent source in a real virtual environment with a `.pth` entry. This is necessary for isolated `python -I` verifier children; setting only `PYTHONPATH` is insufficient. Follow `../packaging/README.md` for the full installation and retained source checks. The interpreter must support that distribution's Python syntax. The five plugin directories must contain their original manifests, contracts, implementations, verifiers, and frozen `uv.lock` files; `uv` must be on `PATH`. Run `uv sync --frozen` once within each plugin directory before collecting timing. Preserve source hashes before and after preparation.

Copy only `baseline.py`, `exploration.json`, `inputs/`, and the original five plugin source trees into the terminal workspace for the baseline pilot. Do not copy historical answer files, account settings, or credentials. Do not print the terminal environment or the complete `RUSH_REQUEST` file. The runner reads only the official gateway variables in memory, confirms that the gateway/model/token agree with the RUSH request, and constructs `ModelConfig` with an explicit gateway URL and attempt credential. It cannot fall back to the public OpenRouter endpoint. No API key is written to configuration or results.

Within the copied experiment directory, first inspect the offline plan:

```sh
python baseline.py plan --plugins /rush/workspace/policycheck-final/plugins --case pc-coverage-timeline --trial 1
```

This does not import NanoAgent, inspect gateway credentials, or call a model. Execute a single pilot only when the official RUSH terminal and experimental budget are ready:

```sh
python baseline.py run --plugins /rush/workspace/policycheck-final/plugins --case pc-coverage-timeline --trial 1 --output /rush/workspace/policycheck-final/evidence/pilot-01
```

Then, after inspecting the pilot's actual result and usage, use a new output directory for the planned batch:

```sh
python baseline.py run --plugins /rush/workspace/policycheck-final/plugins --all --output /rush/workspace/policycheck-final/evidence/exploration-01
```

An existing attempt directory is never overwritten. A repeated attempt after an interruption needs a new output directory and must be disclosed as a retry. The original evidence stays in place.

The model is immutable within an active RUSH terminal session. The client records the model pinned in `RUSH_REQUEST`; it does not assert a separately observed response-model ID. At the time of preparation, the parent's capability check reported only the real model `deepseek/deepseek-v4-flash-0731`. Multiple trials of this one model are not evidence for multiple models. A second model on RUSH requires genuine platform availability and a new correctly pinned terminal.

For the separately authorized comparison through direct OpenRouter, the comparison driver may supply an explicitly different gateway adapter to `execute_one`. Its evidence must label `execution_environment` and `model_identity_source` accurately and set `rush_attempt_id` to `null`; it must never be presented as an official RUSH attempt. An optional adapter `before_call(messages, tools)` performs admission/budget checks before dispatch. Rejection is retained as `model_admission` and does not count as an actual model call. This does not change the standalone `baseline.py run` command's requirement for the official RUSH environment.

## Evidence and metric definitions

Every attempted task has `input.json`, `prompt.json` when setup succeeds, `events.jsonl`, `runtime.log`, `model-calls.json`, `agent.json`, `result.json`, `state.json`, and a fresh `workspace/`. Import failures are recorded as `runtime_import` with zero dispatched calls. A caught exception also produces a redacted `failure-trace.json` with ordinary source-location traceback text and no frame-local variables. `state.json` starts as `started` and ends as `finished`; an abrupt process kill can leave it unfinished. Preserve such directories when reporting failures. `events.jsonl` is flushed for each event, preserving observations received before an interruption. `batch.json` summarizes a completed or deliberately stopped batch.

- **Output and success:** `result.json.output` is the actual submitted structure. `verdict` is the original independent deterministic task verifier's result, not a comparison against a stored expected output. Success requires `valid is True` and at least one recorded model call in this baseline. All failures have a stage, exception type, and redacted error message where execution reaches the error handler.
- **Token use:** each model call preserves the normalized usage returned by NanoAgent. `prompt_tokens`, `completion_tokens`, `total_tokens`, `cached_tokens`, and `reasoning_tokens` each aggregate to `{value, known_sum, missing_calls}`. A field omitted by any call has `value: null`; it is not treated as zero. A failed request without response usage is also unknown, even if the provider charged for it. Cached tokens are a subset of input tokens, and reasoning tokens are a subset of output tokens; do not sum them twice.
- **Latency:** `wall_s` measures setup, original agent/tool execution, final verification, and model-client cleanup within an attempt. It includes source hashing and evidence writes before cleanup but excludes the final summary writes. `model_time_s` sums measured query durations, including failed/cancelled calls. `final_verification_observed_s`, when available, is the interval between the task-result and task-verdict events. It includes surrounding event work and is not claimed as isolated verifier CPU time. `agent.json.profile` retains the original NanoAgent model/tool profile when available.
- **Trace:** each `measurement.model.started` event contains the actual messages and tool schemas supplied to the original model. Each finished event includes its output content, raw tool-call argument strings, returned normalized usage, and error. Task events preserve observed tool results and the final output/verdict. Normalized usage is not the complete raw provider HTTP response; actual gateway usage/billing records should be retained independently.
- **Identity:** evidence contains input, plugin source, configuration, client, and selected NanoAgent implementation hashes. The plugin source hash excludes generated local environments and caches. It includes contract, manifest, lockfile, implementation, verifier, and other source files. Runtime SDK version/source hashes distinguish the installed runtime from the older repository checkout.
- **Credential hygiene:** exact gateway/attempt credentials and the gateway URL are redacted before persistence; common authorization/key fields are also masked. Redirected runtime output is line-buffered so a credential split across separate writes is still removed. SDK wire logs are not enabled. Task data are synthetic course inputs; traces should still be reviewed before public distribution.

## Offline client verification

From the project root:

```sh
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest final/tests/test_baseline.py -q
.venv/bin/ruff check final/experiment/baseline.py final/tests/test_baseline.py
```

The tests use synthetic gateway records and stub model responses. They check actual-result capture, partial failures, unknown-token accounting, exact main-task selection, rejection of ambiguous JSON and environment mismatches, redaction across writes, and preservation of previous attempts. They make no paid calls and are not included as experimental success trials.
