# Complete-runtime installation and provenance

The official terminal's installed `nanoagent` CLI export is intentionally slim. Pilot 01 has no structured outcome and its original terminal output is unavailable; neither its exact error nor its call count is established. Pilot 02 could not import the full plugin runtime and the captured terminal reports zero model calls. Pilot 03 using the complete source failed with `UnsupportedOperation: fileno`, also before any model call. Pilot 04 then passed with three actual model calls. The first v1 comparison sequence exposed a second logging-lifetime bug: one success followed by seven zero-call instrumentation failures. All eight v1 positions are retained outside the v2 performance denominator; its three paid model calls remain part of total expenditure. Version 2 was checked in a fresh process with two consecutive real MCP executions and independent verifier calls using an explicit offline scripted model.

The complete, unmodified runtime used for this project comes from the user's installed RUSH Lab update:

```text
app/2026-11-23T03-56-59-663Z-7ac1754/mochi-lab/nanoagent/site/nanoagent
```

It declares NanoAgent version `0.7.0`, the same version string as older code with different content. Therefore version alone is insufficient: `runtime_preflight.py` records every source file's SHA-256 and length and hashes that manifest. The local full-runtime preflight produced source-manifest SHA-256 `4c3c15a1057477c6f17ca3c7f30de12de0aa58914b7fa74889b2a1719a76e2fe`. It also records installed dependency versions and API signatures. The source is used privately in the course experiment; this repository's packaging scripts do not redistribute the third-party runtime.

## Why a real interpreter environment is required

NanoAgent independently validates results in fresh subprocesses launched as:

```text
<sys.executable> -I -m nanoagent helper verifier
```

`-I` intentionally ignores inherited `PYTHONPATH` and user site packages. Adding the full source to `PYTHONPATH` only fixes the parent process; its verifier child can still find a different or missing runtime. Do not remove `-I` or modify NanoAgent's helper launcher. `install_runtime.py` instead creates a new virtual environment and installs a plain-path `.pth` file into **that environment's** site-packages. This file points first to the complete runtime source and then to explicitly supplied dependency directories. Both parent and isolated helper resolve the same original implementation.

This is a source-linked local installation, not a self-contained wheel. The linked directories must remain present and unchanged for the experiment. It performs no downloads and does not read account settings, request files, environment credentials, or API keys. It refuses to overwrite an existing environment and records its configuration in `policycheck-install.json`. The experiment sources remain unmodified; wrappers named `policycheck-baseline` and `policycheck-final` launch them from the installed environment.

## Install inside the RUSH terminal

Adjust the `--experiment` directory to the actual location of `baseline.py`, `comparison.py`, `history.py`, and `exploration.json`. The dependency locations below are the ones observed during this session; they are not universal paths.

```sh
python install_runtime.py \
  --venv /rush/workspace/policycheck-final/runtime-venv \
  --source-site /rush/workspace/policycheck-final/nanoagent-source/site \
  --dependency-site /rush/workspace/.rush/python/lib/python3.12/site-packages \
  --dependency-site /opt/rush/clis/76c33b0c62eea96c4777657a40cc1136/harness/site \
  --dependency-site /usr/local/lib/python3.12/site-packages \
  --experiment /rush/workspace/policycheck-final/final/experiment
```

The separate SlimConfig installation used by the terminal was pinned to upstream commit `c28b20bb2fe19a58a45ba7756c95451f77f56a63`, as recorded by the installation operator. The preflight also records the actual imported distribution version. Dependency installation should be finished before measuring and kept identical across compared arms.

Run the offline preflight using the new interpreter, retaining `-I`:

```sh
/rush/workspace/policycheck-final/runtime-venv/bin/python -I runtime_preflight.py \
  --source-site /rush/workspace/policycheck-final/nanoagent-source/site \
  --plugins /rush/workspace/policycheck-final/plugins \
  --config /rush/workspace/policycheck-final/final/experiment/exploration.json \
  --output /rush/workspace/policycheck-final/evidence/runtime-preflight.json
```

The preflight constructs no model and makes no provider requests. It checks that the parent and a newly spawned isolated child import the expected complete source; verifies the `run_task` and `ModelConfig` interfaces; and executes the original independent `verify_input` helper on all five prepared inputs. Passing this check is setup evidence, not a real-model task pass. A later pilot still needs to test the entire agent/MCP/submit/final-verifier path.

Use the same new interpreter or its installed wrapper for the baseline pilot and both comparison arms. Do not use the slim distribution's separate Python for the verifier or one arm. Keep the successful VM preflight alongside final experiment evidence; the included `local-runtime-preflight.json` is explicitly local-only evidence.

## Logging and early failures

The measurement client now creates an attempt record before importing NanoAgent. A missing runtime is retained as `failure_stage: runtime_import`, zero model calls, and no output/verdict. It also stores a redacted ordinary traceback without frame-local variables or environment dumps.

MCP subprocesses need a real file descriptor for stderr. The client supplies an in-memory pipe and redacts the drained text before it reaches `runtime.log`; raw stderr is never first staged into a disk log. An offline test runs an actual subprocess that emits a synthetic secret in separate writes and confirms that only its redacted form is persisted.

Before final measurements, freeze the successful client version, current runtime source manifest, dependency versions, dataset manifest, and settings. Preserve each failed setup pilot; do not silently reuse its directory or relabel it as a successful attempt.
