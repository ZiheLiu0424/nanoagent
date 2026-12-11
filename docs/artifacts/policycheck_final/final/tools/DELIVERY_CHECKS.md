# Final delivery sequence: public code/evidence, local report

These are operator instructions, not a claim that the final collection,
publication or Canvas upload has completed. No command below dispatches a model.
Do not package the still-running primary experiment as complete.

## 1. Complete the evidence and audit it

Retain all 210 planned primary positions, the independent verdicts, separate
incomplete second-model probe, interruption evidence and session boundary
records. Use the actual completed primary directory and the real auxiliary
collections:

```sh
make -C final analyze \
  PRIMARY_RUN=final/evidence/comparison/model_1-v2 \
  SUPPLEMENTARY_RUN=final/evidence/supplementary/model_2-v2 \
  INCOMPLETE_PROBE=final/evidence/comparison/model_2-v2
```

Do not use `--allow-partial` for final delivery. The public/full package gates
require `analysis.complete == true`, no missing primary requests, every
`analysis.sources` file present with its exact byte count/SHA-256, included
figures, unchanged frozen experiment hashes, and all mandatory offline fixtures.

## 2. Synchronize the fork code snapshot

The actual fork worktree is `/private/tmp/policycheck-final-evaluation`, branch
`codex/policycheck-final-evaluation`. Its artifact is under
`docs/artifacts/policycheck_final/`, not under `nanoagent/examples/`.
Use `collect_files(root, "code")` and `required_sources(files)` to get the approved
source/fixture set. Compare file bytes, copy only changed/missing approved paths,
and regenerate the artifact's `SOURCE-MANIFEST.json` from those exact bytes.
Preserve the sibling `final/`, `plugins/`, and `artifacts/` layout.

At the initial delivery-preparation check, these existing paths differed from
the branch and needed synchronization (repeat the comparison before committing):

```text
final/report/README.md
final/report/project.json
final/report/rubric-audit.md
final/tests/test_package_final.py
final/tools/PACKAGING.md
final/tools/analyze_results.py
final/tools/build_final_report.py
final/tools/package_final.py
```

This `final/tools/DELIVERY_CHECKS.md` is also new. The four frozen experimental
files, original plugins, datasets and historical fixtures did not need source
changes. Keep the already tracked empty plugin `.env` files and original
`src/*.egg-info` package metadata; these are part of the experimental source
digests. If force-staging is needed, stage **only the exact approved path list**
plus the artifact README/manifest, never force-add the entire directory with
test caches or environment files.

Correct the artifact's outer `README.md` sentence that currently says the
release provides the PDF. The intended wording is: the public versioned release
provides complete primary evidence and reproduction tools; the final report PDF
is delivered locally for Canvas. Likewise, the owner should update local
`final/report/project.json`'s `code_checkin_note` before the final report so it
does not promise a public PDF. These report metadata edits are separate from
the frozen experiment implementation.

After committing, inspect a **Git archive of that actual revision**, verify all
`SOURCE-MANIFEST.json` hashes and all five plugin digests, and run the complete
offline test suite from the fresh archive with the prepared interpreter. Retain
the real revision/test result in `final/pr/evaluation-validation.json`; do not
reuse an earlier commit/test count. This receipt is included in public/full
bundles, but excluded from the code snapshot whose commit it identifies.

## 3. Build and verify the public asset

```sh
final/.venv/bin/python final/tools/package_final.py plan --profile public
final/.venv/bin/python final/tools/package_final.py build --profile public
final/.venv/bin/python final/tools/package_final.py verify \
  final/dist/Code_Evidence.zip --test-python final/.venv/bin/python
```

This creates `Code_Evidence.zip` and external `.zip.sha256`/
`.zip.verification.json` sidecars. The manifest must declare `profile: public`
and `final_report_included: false`. The archive excludes the final PDF, its
build/visual-review receipts, and `final/pr/publication.json`; standalone plot
PDFs are included. Required experimental sources/evidence remain inside and are
hash-checked. The actual `make test` result comes from a fresh extraction.

Only this public ZIP and its approved verification/hash sidecars are candidates
for the authorized public release. Do not upload the local full ZIP or report
PDF. After upload, confirm the actual release URL, asset filename/size and its
SHA-256 against the local public artifact. Save that observed result separately
in `final/pr/publication.json`. This receipt is deliberately not embedded in the
asset whose hash it records, avoiding a self-hash cycle.

## 4. Produce the local report and full ZIP

Update local report metadata with the observed publication URL/status. The
already published ZIP is an immutable evidence snapshot: later publication
metadata/receipts and report-only changes need not be inserted back into it.
The report may link the release but must not claim an unobserved Canvas upload.

```sh
make -C final report \
  PRIMARY_RUN=final/evidence/comparison/model_1-v2 \
  SUPPLEMENTARY_RUN=final/evidence/supplementary/model_2-v2 \
  INCOMPLETE_PROBE=final/evidence/comparison/model_2-v2
```

Render and inspect every final PDF page, then record the successful visual review
for that exact PDF digest. The full builder retains the PDF SHA/byte-count and
visual-review gates. Finally:

```sh
final/.venv/bin/python final/tools/package_final.py build --profile full
final/.venv/bin/python final/tools/package_final.py verify \
  final/dist/PolicyCheck_Final_Reproduction.zip \
  --test-python final/.venv/bin/python
```

The full ZIP remains local and includes the final PDF, its build/review receipts
and the publication receipt. Public/full files common to both snapshots should
have identical hashes except intentionally updated post-publication metadata or
documentation; the four frozen experimental files and raw evidence must remain
unchanged. Each ZIP has its own external SHA-256. Creating these artifacts is
distinct from uploading the report PDF to Canvas.
