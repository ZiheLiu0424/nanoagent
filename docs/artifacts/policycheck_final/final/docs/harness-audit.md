# Final project: harness and measurement audit

Audit date: 2026-12-11. This is a source audit, not a record of new model runs. No provider credentials were read, no paid requests were made, and no harness improvement was implemented during this audit.

## Versions and scope

- Historical, clean local baseline: `57714f62880eee11319765854e398af61e67b7b7` (NanoAgent 0.7.0), still checked out in `.upstream/nanoagent`.
- Newly fetched production source audited using `git show`, without changing the checkout: `189454718dad10404b92147b52dc07b3e6a8e598`.
- Existing five plugins remain version `0.1.0`; each main task is `runner: agent`, with one deterministic computation tool, no network hosts, and `reference: null`. Do not substitute the `-local` task when reporting an agent run.
- The final rubric requires Task 0 exploration before implementing improvements, per-task/per-model measurements, numerical same-model baselines, repeated trials, all member NetIDs, a final PDF, and a code PR or the stated ZIP fallback.

The old milestone's successful runs are historical evidence, not a substitute for the new Task 0 or final comparison.

## Latest RUSH source: model choice and its present limitation

Two details must be kept separate:

1. **The Terminal session API has an official model override.** [`helpinghands/src/server/routes/benchmark.js`, lines 150–187](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/helpinghands/src/server/routes/benchmark.js#L150) accepts `model` at session creation and uses `string(model, 'model', {optional: true}) ?? aiSettings.MODEL.model`. The CLI [`nanoagent/src/nanoagent/cli/harness.py`, lines 67–86 and 332](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/cli/harness.py#L67) exposes that field.
2. **The released worker is currently typed/priced for only one real model.** [`nanoagent/src/nanoagent/uploaded/worker.py`, lines 69–73](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/worker.py#L69) defines only `deepseek/deepseek-v4-flash-0731` and the acceptance fixture `test/model`. Its advertised `capabilities.models` comes from those configured prices (lines 249–259). [`helpinghands/src/server/benchmark/plan.js`, lines 7–15](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/helpinghands/src/server/benchmark/plan.js#L7) rejects any model absent from the worker's advertised list.

Therefore **the existence of `model=` does not establish that multiple real models are available**. After sign-in, read the actual worker capabilities before selecting a model. Do not use `test/model` as a real LLM result. Do not relabel different CLIs such as Claude Code, Codex, Pi, and NanoAgent as different underlying LLMs: this RUSH setup runs them on the session's pinned model.

The production student guide explicitly says the CLIs use DeepSeek V4 Flash and asks for five independent runs: [`rush-lab-student-guide.md`, lines 24–45](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/rush-lab-student-guide.md#L24). That is evidence of a mismatch with the final rubric's multi-model instruction, not permission to claim that requirement has been met. If the live capabilities still expose only one real model, record the constraint and seek course clarification; any separately authorized external-model supplementary experiment must be labeled with its actual environment.

Other relevant restrictions:

- The ordinary Apps/Session path is still fixed to DeepSeek by [`helpinghands/src/server/ai-settings.js`, line 14](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/helpinghands/src/server/ai-settings.js#L14).
- Formal published benchmarks also pin the server-selected model and provider routing. Defaults in [`helpinghands/src/server/benchmark/limits.js`, lines 50–60](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/helpinghands/src/server/benchmark/limits.js#L50) are DeepSeek V4 Flash and providers `deepinfra,nebius`. These are not request-controlled benchmark settings.
- A Terminal session pins one model. [`nanoagent/src/nanoagent/uploaded/policy.py`, lines 111–118](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/policy.py#L111) rejects requests naming another model. Use `$RUSH_MODEL` within that session.
- A member has one live Terminal session. Opening another while it exists joins it; a new `model` is then not applied (`routes/benchmark.js`, lines 175–180). End the current shell normally before starting a separate model session. Merely closing a browser tab does not prove the session ended.

## Supported entry point and custom CLI installation

After RUSH Lab itself is signed in and its worker is ready, the current source supports this terminal entry point:

```sh
nanoagent harness plugin=pc-coverage-timeline harness=shell workspace=comp-480-580 model=deepseek/deepseek-v4-flash-0731
```

Run that through the installed/current NanoAgent executable, not the historical 0.7.0 workbench entry point. The command uses RUSH Lab's approved connection and does not need a provider key copied into chat or an output artifact. Do not print its connection files or environment.

Important: some `nanoagent harness` help text still shows one-shot `harness=codex prompt=...` examples. The current server's `startSession` explicitly accepts only `harness: shell` plus `interactive: true` (lines 167–170). Formal scored cases use `POST /benchmark/runs`. Use the actual current server contract, not the stale one-shot example.

Inside the shell:

- `pip install` writes into `.rush/python`; `npm install -g` writes into `.rush/npm`.
- Install a custom, pinned CLI there, then first run it as `rush policycheck-final ...`. RUSH records that program's model requests, command activity, and run identity and remembers the program for later sessions.
- All model SDK traffic should use the existing `OPENAI_BASE_URL`/`OPENAI_API_KEY` pair and `$RUSH_MODEL`. Those environment variables are short-lived gateway credentials; do not display or save them.
- [`shell/shell.py`, lines 87–101](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/reference_harnesses/shell/shell.py#L87) prepares those values; [`shell/rush.py`, lines 206–239](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/reference_harnesses/shell/rush.py#L206) associates the command's process tree with its own recorded run.
- For a formal scored benchmark, a remembered custom command is named `rush <program> [<arguments>...]`; the platform appends the case prompt as the final argument. The parser is defined in [`helpinghands/src/server/benchmark/harness.js`](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/helpinghands/src/server/benchmark/harness.js). Its arguments must fit that interface.

The uploaded harness ZIP/build contract is a separate supported route, documented in [`nanoagent/docs/contracts/uploaded-harness-v1.md`](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/docs/contracts/uploaded-harness-v1.md). Prefer the terminal-installed CLI if that is sufficient; do not confuse source packaging, successful installation, an observed terminal execution, and a scored benchmark result.

## Task tools and validation in the terminal

RUSH's free-form Terminal does not automatically give every CLI the plugin's tools. Native `nanoagent`/`mgen` wrappers start the current plugin's first task's tools, obtain their scoped broker access, and construct a config using the session's model. The implementation is [`shell/rush.py`, lines 265–308](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/reference_harnesses/shell/rush.py#L265), with tools started by [`uploaded/runner.py`, lines 1434–1459](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/runner.py#L1434).

Consequences:

- Do not assume a custom CLI can call the same broker tools merely because it is in the same shell. Scope and ownership are deliberate. For a fair standalone extension experiment, give both the baseline and modified CLI the same own installed plugin computation implementation and schemas; otherwise differences in tool access confound the harness comparison.
- A free-form session is **unscored**. `ended` means the shell ended, not task success. Capture the agent's actual structured result and independently run each plugin's deterministic verifier. A model saying it succeeded is insufficient.
- The main task descriptions instruct the agent to submit results, but the terminal wrapper only exposes the task's computation tools. It is not identical to the old `run_task` execution which adds NanoAgent's `submit` tool. Preserve this distinction in Task 0 and avoid silently inventing an equivalent interface.
- In formal scored cases, the harness writes `answer.json`; the worker freezes the workspace, reads it, and runs the private deterministic verifier. The custom harness must not receive oracle answers or private reference inputs.

For exact replay of the existing structured tasks, the historical CLI already has a usable public entry point:

```sh
nanoagent plugin agent config=<run.yaml> home=<unique-run-folder>
```

The config type is `nanoagent.cli.plugin.PluginOpenRouterAgentConfig`, with `plugin`, main `task`, `arguments`, `inputs: []`, `timeout`, `llm`, and `harness`. `llm` includes model, temperature, max tokens, attempts, timeout, and explicit prices; harness settings include max steps, cost/token/context limits and hooks. Its result, verifier, ATIF conversation, and run configuration are saved. That CLI's default OpenRouter config reads `OPENROUTER_API_KEY` and the public provider endpoint, so **do not use it unchanged inside RUSH and assume the gateway has been respected**. An explicit gateway-capable adapter must use RUSH's supplied base URL and attempt token without persisting either.

Historical CLI and integration sources:

- [`cli/plugin.py`, lines 1–20 and 220–270](https://github.com/RUSH-LAB/nanoagent/blob/57714f62880eee11319765854e398af61e67b7b7/nanoagent/src/nanoagent/cli/plugin.py#L220).
- [`plugin/tasks.py`, `run_task` and `_run`](https://github.com/RUSH-LAB/nanoagent/blob/57714f62880eee11319765854e398af61e67b7b7/nanoagent/src/nanoagent/plugin/tasks.py#L160).
- [`plugin/verifier.py`, lines 73–89](https://github.com/RUSH-LAB/nanoagent/blob/57714f62880eee11319765854e398af61e67b7b7/nanoagent/src/nanoagent/plugin/verifier.py#L73).

The standalone verifier runs in a fresh restricted process and invokes the verifier twice to catch nondeterminism. A final harness should use that supported verifier path rather than replacing it with a model judge or an answer equality check alone.

## Minimal structured-history improvement, to implement only after Task 0

Recommended scope: an opt-in history layer around the main task execution, with baseline and modified mode sharing all other code. For these five explicitly audited, pure, structured tasks only, retain a result after it has passed the task verifier. An exact repeated request can reuse that result and run the deterministic verifier again, avoiding the repeated model/tool loop while preserving the correctness check.

The clearest seam is the caller of `plugin.tasks.run_task`. The old web equivalent is `web/plugin_agent.py:TaskTool.run`, lines 114–132, but changing the production web app is unnecessary for an installable experimental CLI. Do not change the released `plugin/v0001` schema just to add the experimental option.

Minimum safety and fairness requirements:

1. Explicit allowlist or explicit audited pure-task declaration. Reject tasks with external/file-derived state or side effects; never infer purity from an empty network list alone.
2. Key includes canonical typed arguments, plugin source/package digest, contract and verifier version, main task ID, harness version, exact model ID, and all effective model settings. Preserve list order. Reject non-finite JSON and malformed inputs before lookup.
3. Scope history to the benchmark episode and model. Start empty each trial. Never preseed it with expected outputs or old evaluation results.
4. Cache only complete outputs with an accepted independent verdict. Failed, refused, partial, or malformed results never populate history.
5. On a hit, verify the cached output against the current inputs again. A changed source digest, tampered cache, invalid output, or changed settings must not return a stale success.
6. Record lookup/hashing/verifier time and cache hits/misses. Hit usage is structurally zero only when the trace proves no model call was dispatched; do not manufacture provider-reported usage.
7. Include changed-input invalidation cases and zero-repeat cold cases. Report cold overhead and gains conditional on repetition; do not generalize a repeat-heavy workload into universal efficiency gains.
8. Do not claim this optimization skips all validation: it deliberately retains deterministic final validation and skips repeated agent computation.

A sensible primary comparison uses identical episode sequences for both modes, e.g. first request, exact repeated request, one changed-field request, and its repeat, with fresh cache per episode. Vary dataset size/complexity within each task, use at least five independent trials, and alternate/randomize mode order. Declare the repeat mix in advance and separately report unique-input performance.

## Measurement and failure accounting

Keep raw task/model rows, not only totals. Recommended columns:

`phase, task, case_id, episode_id, trial, mode, requested_model, actual_model, source_digest, settings_digest, input_digest, cache_hit, model_calls, input_tokens, cached_tokens, output_tokens, total_tokens, wall_s, model_s, verifier_s, success, failure_stage, failure_reason, run_id, attempt_id, trace_path`.

For each physical model request preserve provider response/generation ID when available, normalized usage, duration, request settings, and whether it reached upstream. Strip auth headers and credential values before persisting traces.

Current RUSH normalized usage is defined by [`uploaded/usage.py`](https://github.com/RUSH-LAB/nanoagent/blob/189454718dad10404b92147b52dc07b3e6a8e598/nanoagent/src/nanoagent/uploaded/usage.py):

- Input includes cached reads/writes; output includes reasoning. Cache and reasoning counts must not be added again to the total.
- Chat Completions: `prompt_tokens`, `completion_tokens`, `prompt_tokens_details.cached_tokens`.
- Normalized stored names: `input`, `output`, `total`, `cache_read`, `cache_write`, `reasoning`.
- Unknown counters stay `null`, not zero. Aggregates carry both `known` and `missing` for each field.
- Only a proven non-dispatched request, or a complete run with zero model calls, supports zero usage.
- The trace projection exposes each model call's normalized usage (`uploaded/projection.py`, around lines 196–203). Downloading raw traces is preferable to reading rounded dashboard values.

For the old plugin agent baseline, `outcome.agent.profile` retains `usage`, `duration_s`, and per-step `model_calls`; `normalize_usage` preserves `cached_tokens` in `nanoagent/profiler/__init__.py`. If using the web app, nested task model calls are reclassified as `kind: tool` and included in the final profiler total. Do not count only the outer agent.

Use a monotonic end-to-end wall timer around the complete task invocation, including the same setup, history lookup (modified mode), task execution and final verification. Preserve finer timers separately. Do not equate summed model duration with end-to-end latency. In the production student guide, non-NanoAgent Dashboard latency can be unavailable; report that field as unavailable and label any independently measured CLI wall time as such.

Always retain failures and spent tokens. Failure stages should distinguish provider admission/auth/rate limit, model request, malformed tool arguments, tool execution, no submitted result, schema failure, verifier rejection, and timeout. If a task raises before returning `TaskOutcome`, preserve already-emitted model records or wrap model calls for measurement so earlier paid work is not lost. Do not rerun only failures and then report the successful rerun as the original trial.

Runtime cost computed from configured token prices is not an OpenRouter invoice. Keep provider accounting separate from estimated runtime cost, as the milestone's evidence already did.

## Completion evidence still required

This audit establishes interfaces and constraints only. The final must still obtain:

- Live RUSH identity, worker readiness, and available model capabilities.
- Task 0 traces before implementation, per task and actual available model.
- A real terminal installation and execution of the final CLI.
- Paired numerical results with repeated trials and all failures retained.
- Independent correctness, stale-cache, altered-input, and corrupted-cache checks.
- Reproducible plots, exact source revisions, and the final PDF.
- A submitted PR with a concrete change and validation summary, or the rubric's code ZIP fallback if the repository workflow cannot be completed.

No such completion is implied by this audit file.
