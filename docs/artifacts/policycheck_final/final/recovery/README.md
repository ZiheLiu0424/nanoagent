# Separately versioned Gemini compatibility experiment

The original `final/experiment/` sources and the 32 recorded positions in
`final/evidence/comparison/model_2-v2` remain unchanged. The new `v3/` directory
defines a separate comparison; its results must never be spliced into that old
collection. The original RUSH comparison remains a separate within-model result.

## Why the original collection stopped

The final recorded request was denied before its next model dispatch because the
provider's cumulative key-usage reading fell below a previously observed value.
The old controller then stopped the collection. That evidence does not establish
that the key's allowance had been exhausted.

Of the other 31 records, 19 had already received `Submitted.` from the submit tool
when the extra model call needed to finish the agent returned an API error. A
fresh, offline independent-verifier audit accepts all 19 retained submissions,
but this post-hoc finding does not turn them into successful original requests.
Eight records omitted schema-required nullable fields; four ended with an empty
normalized reply before submission. See the sanitized, hash-bound diagnosis in
`../evidence/recovery/submission-diagnosis.json`.

## Shared compatibility condition

Both new arms append the same instruction to the original task system prompt:

> Execution requirements: Include every required property in a tool call,
> including properties whose value is null. Copy the complete structured tool
> result into submit without omitting fields. If a tool reports an argument error,
> correct the arguments and call it again. After submit returns Submitted.,
> respond with exactly Done. and make no further tool calls.

The exact string, including whitespace, its SHA-256, and its version are recorded
in `PROMPT_PROFILE`, the collection protocol, and the frozen source receipt. The
effective prompt is recorded in `prompt.json` and the actual model-start events.
The history identity includes the profile. No final reply is synthesized: a
non-cached request still waits for the real model to finish, then runs the
original independent task verifier. The history library is byte-identical to the
original version. No oracle is supplied to the agent.

The baseline is therefore the original NanoAgent execution flow with the shared
compatibility prompt and history disabled. The modified arm has the same prompt
and settings, with verified-result history enabled. Differences between this
configuration and the earlier RUSH or Gemini configuration cannot be attributed
solely to the underlying model.

## Budget and execution

The gateway requires a non-resetting key capped at no more than USD 0.50. It
inherits the previous ledger's initial usage, checks, key/model identity, and
maximum observed usage. A lower provider reading triggers at most three extra
read-only key queries after 1, 2, and 4 seconds. Every observation is retained.
Persistent rollback stops before another paid dispatch. The high-water mark is
never reduced; no paid-request retry or budget increase is introduced.

The five-task compatibility pilot is separate from the formal denominator. The
formal plan starts from empty histories and repeats the existing public 210
positions: five tasks, five paired trials per task, four requests per arm
(`A, A, A', A'`), plus ten cold-control positions. Failures remain recorded.

These commands require an already prepared full NanoAgent runtime, installed
plugins, `uv` on PATH, and an explicitly authorized owner-only key file. They are
not Makefile targets and will make paid model calls. Supply paths appropriate to
the prepared runtime; never paste a credential into a command or report.

```sh
python final/recovery/v3/openrouter_gateway.py explore \
  --settings final/experiment/exploration.json \
  --output final/evidence/recovery/model_2-v3-pilot \
  --prior-ledger final/evidence/comparison/model_2-v2/cost-ledger.json

# Only after inspecting the pilot and freezing source/runtime/data identities:
python final/recovery/v3/openrouter_gateway.py run \
  --settings final/experiment/exploration.json \
  --output final/evidence/comparison/model_2-v3 \
  --prior-ledger final/evidence/recovery/model_2-v3-pilot/cost-ledger.json
```

The prior ledgers are read without modification. An existing destination cannot
be used to silently change the protocol or replace failed records. The raw
transport diagnostics remain outside the public bundle; their sanitized findings
are retained in the diagnosis. The supplied offline tests and prompt/MCP check
make zero provider calls.
