# Portable code, public evidence and the local complete bundle

The packaging tool has no model, login, payment, Git, upload, or private-setup
operation. It preserves the source layout expected by the tests:

```
policycheck-final/
  final/        # pinned workbench, data/oracles, tests, analysis/report tools
  plugins/      # all five original plugin source trees and independent verifiers
  artifacts/evidence/
                # historical summaries, 19 run fixtures, unit/mutation proof
  BUNDLE-MANIFEST.json
```

The `public` and `full` profiles also include retained final evidence, setup
failures, the incomplete second-model probe, recovery sidecar, accounting/session
records, generated analysis and figures. **Only the local `full` profile includes
the final report PDF and its build/visual-review receipts.** The final PDF is
delivered locally for Canvas; it is not part of the public release asset. The
historical 282-test / 19-run /
320-rejected-mutation records retain their original dates; they are not current
final test results. Fresh-extraction test status is recorded separately.

The current revision keeps two **separate complete 210-position collections**:
the original RUSH `model_1-v2` experiment and the Gemini `model_2-v3` comparison
using the same explicit compatibility prompt in both arms. All 420 completed
positions belong in the final analysis. The old 32-position `model_2-v2` probe
remains separately labeled and is never overwritten or treated as part of the
new comparison. Completed failures count as completed positions; packaging does
not require every task to succeed or remove failures to satisfy a gate.

`evidence/independent-audit.json` also records an additional local audit of
physical history-cache files. Those 55 cache files are intentionally excluded
from the archives; repeating that extra physical-cache audit requires the
retained local cache as described in the receipt. The standard offline analysis
and report pipeline uses the included raw request, call and verification records
and does not require those cache files.

## Source inventory for a fork commit

From the project root:

```sh
final/.venv/bin/python final/tools/package_final.py plan --profile code
```

This prints JSON with the exact `files` list and checks that all 19 historical
run fixtures and required lockfiles are present. It does not copy or publish
anything, inspect private file content, or require completed model experiments.
The same list is available programmatically:

```python
from pathlib import Path
from final.tools.package_final import collect_files, required_sources

root = Path.cwd()
files = collect_files(root, profile="code")
required_sources(files)
# Copy each root / name to workbench_root / name without flattening paths.
```

The code profile also includes bounded, genuine audit-test fixtures: the five
Task 0 app traces, all 32 recorded positions of the incomplete second-model
probe and its cost ledger, the first-session interruption archive/recovery
sidecar, and the primary model's protocol. These are required to run the actual
report audit tests without skips or substituted data. The complete 210-position
primary model record collection, final analysis and figures remain in the
public/full bundles; the final PDF remains local-full-only. The inventory gate
checks the five Task 0 groups, exactly 32 probe
records and their supporting files as well as all 19 historical runs.

Recovery source selection is an exact list, not a recursive inclusion rule:
`final/recovery/README.md`, the four `v3/*.py` experiment files,
`diagnose_transport.py`, `diagnose_completion_prompt.py`, `audit_v3.py`, and the
named offline recovery tests. Bounded code-profile proof consists of the v3
formal/pilot protocols and the root recovery freeze, sanitized submission
diagnosis, runtime preflight, compatibility-check and final accounting receipts.
The actual report tests also require the pilot batch, cost ledger, budget
observations, and all five pilot task groups. Each code-profile task group is
limited to `result.json`, `supplementary.json`, `input.json`, `model-calls.json`,
`events.jsonl`, and `prompt.json`; the inventory gate requires every one of
these bounded fixtures. This preserves the real-data tests in a fresh source
checkout. Pilot workspaces, caches, state and runtime logs are not added to the
code profile. The v3 formal request collection and its budget observations,
independent final audit, final analysis and figures remain public/full-only.

`final/evidence/recovery/model_2-diagnostic-01/` and
`model_2-diagnostic-02/` contain unreviewed original provider diagnostics with
account identifiers. Neither directory is traversed or packaged in any profile.
The sanitized `submission-diagnosis.json` summarizes the relevant findings and
retains hashes for provenance; those references do not make the excluded raw
diagnostics part of the archive. The diagnostic source programs themselves are
included, but running them would make paid requests and is not part of package
creation, integrity verification, or the offline test suite.

Keep `final/`, `plugins/`, and `artifacts/` as siblings even when placing this
workbench beneath `docs/artifacts/policycheck_final/` in the fork. The five plugin
`.env` files are original **zero-byte placeholders** included in the frozen
source digests. The tool accepts only these exact paths when their file size is
zero; nonempty `.env` files are refused without reading their content. Git may
ignore the placeholders, so a fork commit must explicitly include the verified
empty files to preserve the recorded plugin digests.
The original `src/*.egg-info/` package metadata is also part of those frozen
digests, including `PKG-INFO` and the text metadata files. Keep these exact public
files rather than regenerating or omitting them; Git ignore rules may require
explicit inclusion of this metadata as well.

## Build the public code/evidence release

Once both complete comparisons and their audited analysis are ready:

```sh
final/.venv/bin/python final/tools/package_final.py plan --profile public
final/.venv/bin/python final/tools/package_final.py build --profile public
final/.venv/bin/python final/tools/package_final.py verify \
  final/dist/Code_Evidence.zip --test-python final/.venv/bin/python
```

The public build checks complete primary analysis, every `analysis.sources`
reference and byte hash, frozen experiment hashes, required fixtures and selected
figures. Its manifest declares `profile: "public"` and
`final_report_included: false`. It excludes `Project_Final_Report.pdf`,
`build-result.json`, `visual-review.json`, and `final/pr/publication.json` even if
they already exist. It keeps standalone figure PDFs in `final/report/analysis/`;
these are plots, not the final report. The public build does not require a final
PDF, so the verified public artifact can be published before the report records
its actual release URL.

The v3 readiness gate additionally verifies all of the following without
importing an experiment module or contacting a provider:

- `source-freeze-v3.json` has schema `policycheck.source-freeze/v3`, the exact
  `final/recovery/v3` source root and exactly the four required source hashes.
  The original `source-freeze-v2.json` is still checked and its own hash must
  equal the v3 freeze's recorded `old_v2_freeze_sha256`.
- The prompt profile has an ID, exact suffix and matching UTF-8 SHA-256. Its
  literal suffix and ID match the frozen baseline source; pilot, formal
  protocol and every formal request use that same profile. Actual uncached
  `prompt.json` system prompts end with the shared suffix.
- Public evaluation/control/plan bytes match their lengths and hashes in both
  the frozen dataset manifest and the v3 freeze. The settings file and pilot
  protocol, runtime preflight and offline MCP-check receipts match their
  separately frozen hashes. The preflight and real-tool offline check passed.
- All five pilot task results and supporting input/call/event/prompt records
  are present. Pilot `source_files` and formal protocol's four individual
  source-hash fields match the v3 freeze, and their settings/runtime identities
  agree.
- The frozen plan generates exactly 210 expected Gemini positions. Every
  completed position and its supporting evidence is included exactly once,
  with the planned case, task, role, arm, trial, input, settings, source and
  prompt identity. Call arrays match reported counts, hit-verification records
  agree with hit outcomes, and failed completions have an explicit stage.
- The audited analysis contains both complete collections (420 requests), and
  every v3 comparison record and its protocol are present in its source proof.

An absent freeze, partial collection, missing raw evidence, changed prompt or
source, or stale analysis blocks release creation. These checks complement the
analysis program's fresh deterministic verification; they are not model tests.

The publication receipt is intentionally outside the public asset whose hash it
records. After actual upload, retain that receipt locally, update local report
metadata with the verified URL, then produce the PDF and local full bundle.
Do not rebuild the published ZIP merely to insert its own hash or receipt.

## Build the local full bundle

First finish the audited analysis/PDF and visually review every PDF page. The
builder requires the PDF SHA-256 and byte count in `final/report/build-result.json`
to match the actual file. Record visual review with `layout_review: "passed"` in
that receipt, or a `final/report/visual-review.json` containing
`{"status":"passed","pdf_sha256":"<actual PDF digest>"}`. This is a human/agent
inspection record, not something the packaging tool asserts automatically.

```sh
final/.venv/bin/python final/tools/package_final.py plan --profile full
final/.venv/bin/python final/tools/package_final.py build --profile full
```

The full build creates `final/dist/PolicyCheck_Final_Reproduction.zip`; the public
build creates `final/dist/Code_Evidence.zip`. Each has an adjacent `.zip.sha256`
file. Both refuse to overwrite an existing ZIP. To create a later
revision, pass a new simple filename with `--name`. It rejects incomplete primary
analysis, missing analysis source references, changed source hashes, an outdated
PDF receipt, and unreviewed layout (the latter two gates apply to the local full
profile). An incomplete *secondary probe* is retained
and may be packaged when the primary analysis is complete and marks it correctly.
Keep the already published v1 ZIP/release intact. Use distinct filenames and
release identity for this two-comparison revision; no code path overwrites an
existing ZIP.

Selected source bytes are never rewritten or sanitized: credential-like content
causes rejection with a filename and category, without printing the secret.
JSON fields and extracted PDF text are checked in addition to byte patterns.
These checks reduce accidental disclosure but do not constitute a general audit
of all personal information. Paths and run identifiers already in the public
research evidence are retained for provenance.

## Verify and actually test a fresh extraction

```sh
final/.venv/bin/python final/tools/package_final.py verify \
  final/dist/PolicyCheck_Final_Reproduction.zip \
  --test-python final/.venv/bin/python
```

This verifies the CRC, allowlist, path safety, full file manifest and every hash,
extracts into a new temporary directory, verifies the exact historical fixture
inventory, and runs the **actual `make -C final test` suite** there. It preserves
venv interpreter symlinks. The adjacent `.zip.verification.json` records the real
exit code and test output. A failed test returns nonzero and is never relabeled
as success. Without `--test-python`, `verify` checks integrity only and does not
claim a test run. Installing the locked dependencies in a fresh environment is
a separate `make -C final install` step documented in `final/REPRODUCING.md`.

The ZIP uses sorted member paths and fixed timestamps, and contains a generated
SHA-256 manifest. Its own hash lives outside the ZIP/PDF to avoid circular hash
dependencies. The following are excluded before content is read: private setup,
credentials directories, nonempty environment files, virtual environments,
runtime source copies, `.git`, `.tools`, `.upstream`, caches, per-run workspaces,
history caches, prior ZIPs, and `final/dist` itself. Only selected historical
test proof is included; account/login screenshots and unrelated milestone
artifacts are not recursively copied.
Official harness `terminal.log` and `events.jsonl` are also excluded: unlike the
measurement client's task traces, those streams do not necessarily pass through
its redactor. Only the separately reviewed official `result.json` and
`accounting.json`, along with the extracted non-sensitive session summaries, are
eligible. The allowlist aims to cover required analysis sources, not every
existing evidence file. The evaluation validation and eventual publication
receipts under `final/pr/` are excluded from the fork's code profile. The
evaluation validation receipt is eligible for public/full bundles, while the
eventual publication receipt is local-full-only to avoid self-reference.

The script was validated with synthetic fixture tests. Creating a release ZIP,
running fresh-extraction tests, publishing a GitHub release, and uploading the
PDF to Canvas are separate actions and must have their own observed receipts.
