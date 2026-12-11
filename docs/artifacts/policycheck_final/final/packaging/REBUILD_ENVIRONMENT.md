# Fresh RUSH VM: bounded dependency reconstruction

This is an offline review and proposed operator procedure, not an executed
installation. It does not replace the retained original preflight or establish
that a new session has already passed validation.

## What the old record establishes

`final/evidence/terminal-setup/runtime-preflight.json` records Python **3.12.16**,
NanoAgent **0.7.0**, MCP **1.30.0**, SlimConfig **0.20.1**, OpenAI **2.24.0** and
AnyIO **4.16.0**. Its complete NanoAgent source-manifest digest is
`4c3c15a1057477c6f17ca3c7f30de12de0aa58914b7fa74889b2a1719a76e2fe`.
The separate SlimConfig install was pinned to
`c28b20bb2fe19a58a45ba7756c95451f77f56a63`.

The old `installed_distributions` field enumerates distributions from every
linked site, then removes duplicate `(name, version)` pairs. It does **not** save
which path an import selected, the package path, wheel hash, or full transitive
installation lock. These four families have two observed versions:

| Distribution | Old enumerated versions | Proposed new selection |
| --- | --- | --- |
| httpx | 0.28.1, 0.29.0 | 0.29.0 |
| idna | 3.20, 3.22 | 3.22 |
| pydantic | 2.14.3, 2.14.4 | 2.14.4 |
| pydantic-core | 2.50.4, 2.50.5 | 2.50.5 |

The proposed selections are the newer observed versions, a reasonable
reconstruction of a separately installed dependency site taking precedence over
the bundled CLI. **That precedence-based hypothesis is not proof of the original
effective versions.** Old VM installation directories are no longer available
at the previously mapped host paths to resolve the ambiguity. Preserve and
disclose the reconstruction boundary even if the new preflight passes.

The accompanying requirements file pins the runtime dependency closure to old
observed versions, plus the exact SlimConfig revision. Installer/venv tools
(`pip`, `pipenv`, `setuptools`, `virtualenv`, `distlib`, `python-discovery`, etc.)
are intentionally not copied from the enumeration. They are not evidence of
the measured import path. `uv==0.13.7` was also enumerated; inspect the actual
`uv` executable separately and preserve that tool version for plugin commands.
Do not copy the later `final/uv.lock` environment into the VM: it was installed
for offline report/tests and can select a newer OpenAI SDK than the experiment.

## Proposed operator commands (not executed by this audit)

Use these after copying the unchanged full NanoAgent source, the frozen
experimental files, original plugin trees and saved evidence to the fresh VM.
The intended dependency target must be fresh; do not overwrite a prior measured
environment. `python` below must first report `3.12.16`.

```sh
python --version
uv --version
python -m pip install --no-cache-dir \
  --target /rush/workspace/.rush/python/lib/python3.12/site-packages \
  -r /rush/workspace/policycheck-final/final/packaging/rebuild-dependencies.txt

python /rush/workspace/policycheck-final/final/packaging/install_runtime.py \
  --venv /rush/workspace/policycheck-final/runtime-venv \
  --source-site /rush/workspace/policycheck-final/nanoagent-source/site \
  --dependency-site /rush/workspace/.rush/python/lib/python3.12/site-packages \
  --dependency-site /opt/rush/clis/76c33b0c62eea96c4777657a40cc1136/harness/site \
  --dependency-site /usr/local/lib/python3.12/site-packages \
  --experiment /rush/workspace/policycheck-final/final/experiment

/rush/workspace/policycheck-final/runtime-venv/bin/python -I \
  /rush/workspace/policycheck-final/final/packaging/runtime_preflight.py \
  --source-site /rush/workspace/policycheck-final/nanoagent-source/site \
  --plugins /rush/workspace/policycheck-final/plugins \
  --config /rush/workspace/policycheck-final/final/experiment/exploration.json \
  --output /rush/workspace/policycheck-final/evidence/rebuild-runtime-preflight.json
```

The first installation command uses the existing pip. If it is unavailable, the
equivalent existing `uv pip install --target ... -r ...` route may be used after
confirming its tool version; neither route requires changing the model client.
Retain the install output and new evidence under fresh names. Do not alter the
pre-existing `runtime-preflight.json`, source-freeze record or comparison
protocol. Plugin `.venv` directories may be recreated with their own existing
`uv.lock` using `uv sync --frozen`; keep original source, empty `.env`, and
`src/*.egg-info` bytes unchanged and recheck the five protocol source digests.

## Additional dependency evidence to capture before more model work

Under the new `runtime-venv/bin/python -I`, record these public fields only:

1. `sys.executable`, Python version, `sys.path` in order and the `.pth` contents.
2. For `nanoagent`, `mcp`, `slimconfig`, `openai`, `httpx`, `httpcore`, `anyio`,
   `pydantic`, `pydantic_core`, `pydantic_settings`, `idna`, `omegaconf`, and
   `yaml`: import without creating a client; record `module.__file__`, selected
   distribution version/path, SHA-256 and byte count of the imported entry file.
3. For every distribution visible through the linked paths, retain its metadata
   directory path and version. Include `METADATA`/`RECORD` hashes. For SlimConfig
   record only `direct_url.json`'s VCS commit ID and whether it equals the pinned
   revision, without copying account or environment settings.
4. For stronger future comparisons, hash each selected package's `.py` and native
   extension files using sorted relative paths, byte counts and SHA-256; exclude
   `__pycache__` and generated bytecode. A version alone cannot establish equal
   contents. No equivalent old dependency file manifest was retained, so new
   hashes establish the new boundary, not retrospective byte equality.
5. Require the full NanoAgent source-manifest digest above, five unchanged plugin
   digests, four frozen experiment digests, unchanged public dataset files and
   all five successful independent input checks. Run the two-consecutive-MCP
   scripted regression with the selected interpreter (no real model) to check
   the helper/subprocess path. Keep `-I`; never patch the helper launcher.

A successful preflight proves the stated import/runtime/input-check boundary;
it does not prove all old dependencies were byte-identical. The 80 completed
requests must retain their original attempts and measurements. Resume only the
remaining predetermined sequence prefix under the new attempt ID. Label the
fresh-session boundary in the report and provide a per-session/rebuilt-session
sensitivity view where useful; do not silently merge old and new runtime
provenance or rerun completed positions to make the records look uniform.
