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

Once the primary experiment and audited analysis are complete:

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
