"""Synthetic-only packaging safety checks; never build the real release here."""

import json
import stat
import zipfile
from pathlib import Path

import pytest

from final.tools import package_final as package


def put(root, name, data=b"public\n"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def archive_fixture(tmp_path):
    root = tmp_path / "source"
    put(root, "final/README.md")
    put(root, "final/datasets/manifest.json", b'{"public": true}\n')
    put(root, "plugins/pc-payment-ledger/.env", b"")
    files = package.collect_files(root)
    output = tmp_path / "bundle.zip"
    package.write_archive(root, files, output)
    return root, output


def rewrite_archive(source, output, transform):
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(output, "w") as new:
        for info in old.infolist():
            new.writestr(info, transform(info.filename, old.read(info)))


def test_allowlist_excludes_private_runtime_workspaces_and_dist(tmp_path):
    wanted = ["final/README.md", "final/uv.lock", "plugins/pc-payment-ledger/.env",
              "final/evidence/interruptions/rush-session-01/events.jsonl",
              "artifacts/evidence/pc-payment-ledger/run-0.json"]
    for path in wanted:
        put(tmp_path, path, b"")
    for path in ["final/private-setup/key.json", "final/.venv/key.py", "final/dist/old.zip",
                 "final/evidence/comparison/model/history/secret.json", "final/evidence/comparison/model/workspace/run.py",
                 "artifacts/evidence/oauth.json", "artifacts/evidence/private-account/session.json",
                 "plugins/pc-payment-ledger/.env.local", "plugins/pc-payment-ledger/.git/config"]:
        put(tmp_path, path, b"not for publication")
    assert package.collect_files(tmp_path) == sorted(wanted)


def test_private_symlink_is_pruned_without_following(tmp_path):
    (tmp_path / "final").mkdir()
    (tmp_path / "final/private-setup").symlink_to(tmp_path / "nonexistent")
    assert package.collect_files(tmp_path) == []


def test_public_symlinks_are_rejected(tmp_path):
    outside = put(tmp_path, "outside.py")
    (tmp_path / "final/tools").mkdir(parents=True)
    (tmp_path / "final/tools/linked.py").symlink_to(outside)
    with pytest.raises(package.PackageError, match="symlink file"):
        package.collect_files(tmp_path)


def test_nonempty_plugin_env_rejected_without_content_read(tmp_path, monkeypatch):
    put(tmp_path, "plugins/pc-payment-ledger/.env", b"private")

    def forbidden(*_):
        raise AssertionError("must not read a nonempty .env")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    with pytest.raises(package.PackageError, match="without reading"):
        package.collect_files(tmp_path)


@pytest.mark.parametrize("data", [
    b"sk-or-v1-" + b"a" * 40,
    b"ghp_" + b"a" * 40,
    b"Bearer " + b"a" * 40,
    b'{"nested": {"api_key": "must not publish"}}',
])
def test_credential_scanner_rejects_without_echo(data):
    with pytest.raises(package.PackageError) as failure:
        package.scan_public_data("public.json", data)
    assert data.decode() not in str(failure.value)


def test_redacted_fields_and_fingerprint_are_permitted():
    package.scan_public_data("public.json", b'{"api_key": "[REDACTED]", "key_fingerprint_sha256": "abc"}')


def test_code_profile_retains_fixtures_but_omits_formal_records_pdf(tmp_path):
    for path in ["final/experiment/history.py", "final/report/test_analysis.py", "final/evidence/comparison/m/result.json",
                 "final/report/Project_Final_Report.pdf", "artifacts/evidence/pc-payment-ledger/run-0.json"]:
        put(tmp_path, path)
    assert package.collect_files(tmp_path, "code") == [
        "artifacts/evidence/pc-payment-ledger/run-0.json", "final/experiment/history.py", "final/report/test_analysis.py"]


def test_public_profile_includes_primary_evidence_but_excludes_final_report_receipts():
    for name in package.REPORT_OUTPUT:
        assert not package.allowed("final/report/" + name, "public")
        assert package.allowed("final/report/" + name, "full")
    assert not package.allowed("final/pr/publication.json", "public")
    assert package.allowed("final/pr/publication.json", "full")
    for name in ("final/evidence/comparison/model_1-v2/sequence/baseline/request-00/result.json",
                 "final/report/analysis/analysis.json", "final/report/analysis/main-comparison-test.pdf",
                 "final/pr/evaluation-validation.json"):
        assert package.allowed(name, "public")


def test_public_archive_declares_profile_and_never_includes_final_pdf(tmp_path):
    root = tmp_path / "source"
    put(root, "final/README.md")
    for name in package.REPORT_OUTPUT:
        put(root, "final/report/" + name, b"private final report artifact")
    archive = tmp_path / "public.zip"
    package.write_archive(root, package.collect_files(root, "public"), archive, profile="public")
    assert package.verify_archive(archive)["profile"] == "public"
    with zipfile.ZipFile(archive) as zipped:
        manifest = json.loads(zipped.read(f"{package.PREFIX}/{package.MANIFEST}"))
        assert manifest["final_report_included"] is False
        assert not any(row["path"] == "final/report/" + name
                       for row in manifest["files"] for name in package.REPORT_OUTPUT)


def test_all_nineteen_historical_fixtures_are_required():
    files = [f"artifacts/evidence/{plugin}/run-{index}.json"
             for plugin, count in package.RUN_COUNTS.items() for index in range(count)]
    assert len(files) == 19
    for index in range(len(files)):
        with pytest.raises(package.PackageError, match="fixture inventory"):
            package.required_sources(files[:index] + files[index + 1:])


def test_code_profile_includes_bounded_real_audit_fixtures_only():
    for path in (
        "final/evidence/task0-app/0.1.0/pc-recheck-planner/events.jsonl",
        "final/evidence/comparison/model_2-v2/sequence/baseline/request-00/comparison.json",
        "final/evidence/comparison/model_1-v2/protocol.json",
        "final/evidence/interruptions/rush-session-01/request-00/events.jsonl",
    ):
        assert package.allowed(path, "code")
    for path in (
        "final/evidence/task0-app/other-version/pc-recheck-planner/events.jsonl",
        "final/evidence/comparison/model_1-v2/sequence/baseline/request-00/comparison.json",
        "final/evidence/comparison/model_2-v2/history/value.json",
        "final/evidence/interruptions/unselected-session/interruption.json",
    ):
        assert not package.allowed(path, "code")


def test_original_plugin_package_metadata_is_included_in_frozen_source_tree():
    for plugin in package.PLUGINS:
        path = f"plugins/{plugin}/src/nanoagent_{plugin.replace('-', '_')}.egg-info/PKG-INFO"
        assert package.allowed(path, "code")
        assert package.allowed(path, "full")


def test_session_evidence_accepts_only_numbered_known_suffixes_in_full_profile():
    names = (
        "terminal-setup/session-03-runtime-preflight.json",
        "terminal-setup/session-03-consecutive-mcp-check.json",
        "terminal-setup/session-03-rebuild.json",
        "terminal-sessions/session-02-final.json",
        "terminal-sessions/session-04.json",
        "terminal-sessions/session-04-final.json",
    )
    for name in names:
        path = "final/evidence/" + name
        assert package.allowed(path, "full")
        assert not package.allowed(path, "code")
    for name in ("session-03-secrets.json", "session-03-anything.json", "session-latest-final.json", "unrelated.json"):
        assert not package.allowed("final/evidence/terminal-setup/" + name, "full")
    for name in ("result.json", "accounting.json"):
        path = "final/evidence/harness-session-04/" + name
        assert package.allowed(path, "full")
        assert not package.allowed(path, "code")
    for name in ("private.json", "terminal.log", "events.jsonl"):
        assert not package.allowed("final/evidence/harness-session-04/" + name, "full")
    for name in ("evaluation-validation.json", "publication.json"):
        assert package.allowed("final/pr/" + name, "full")
        assert not package.allowed("final/pr/" + name, "code")


def test_zip_roundtrip_crc_hash_and_empty_env(tmp_path):
    _, archive = archive_fixture(tmp_path)
    target = tmp_path / "extracted"
    target.mkdir()
    result = package.verify_archive(archive, extract_to=target)
    assert result["integrity"] == "passed"
    assert result["files"] == 3
    assert (target / package.PREFIX / "plugins/pc-payment-ledger/.env").read_bytes() == b""
    assert archive.with_suffix(".zip.sha256").read_text().split()[0] == result["archive_sha256"]


def test_deterministic_zip_bytes_and_no_overwrite(tmp_path):
    root, archive = archive_fixture(tmp_path)
    other = tmp_path / "other.zip"
    package.write_archive(root, package.collect_files(root), other)
    assert archive.read_bytes() == other.read_bytes()
    with pytest.raises(package.PackageError, match="overwrite"):
        package.write_archive(root, package.collect_files(root), archive)


def test_tampered_member_rejected_even_with_valid_zip_crc(tmp_path):
    _, archive = archive_fixture(tmp_path)
    altered = tmp_path / "altered.zip"
    rewrite_archive(archive, altered, lambda name, data: data + b"changed" if name.endswith("README.md") else data)
    with pytest.raises(package.PackageError, match="hash/size"):
        package.verify_archive(altered)


@pytest.mark.parametrize("name", ["../escape", "policycheck-final/../../escape", "/absolute", "policycheck-final/a\\b"])
def test_archive_traversal_is_rejected_before_extraction(tmp_path, name):
    output = tmp_path / "bad.zip"
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(name, b"bad")
    with pytest.raises(package.PackageError, match="relative archive"):
        package.verify_archive(output)


def test_archive_symlink_rejected(tmp_path):
    output = tmp_path / "bad.zip"
    info = zipfile.ZipInfo("policycheck-final/final/README.md")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(info, "outside")
    with pytest.raises(package.PackageError, match="symlink"):
        package.verify_archive(output)


def test_manifest_cannot_add_disallowed_private_file(tmp_path):
    output = tmp_path / "bad.zip"
    row = {"path": "final/private-setup/secret.json", "bytes": 2, "sha256": package.digest(b"{}")}
    manifest = {"schema": "policycheck.release-bundle/v1", "profile": "full", "files": [row]}
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr(f"{package.PREFIX}/{package.MANIFEST}", json.dumps(manifest))
        archive.writestr(f"{package.PREFIX}/{row['path']}", b"{}")
    with pytest.raises(package.PackageError, match="disallowed"):
        package.verify_archive(output)


def test_build_readiness_rejects_incomplete_analysis(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "required_sources", lambda _: None)
    files = ["final/report/Project_Final_Report.pdf", "final/report/build-result.json",
             "final/report/analysis/analysis.json", "final/evidence/source-freeze-v2.json",
             "final/evidence/interruptions/rush-session-01/recovery.json"]
    put(tmp_path, files[2], b'{"complete": false}')
    with pytest.raises(package.PackageError, match="incomplete"):
        package.verify_readiness(tmp_path, files)


def ready_public_fixture(root):
    source = "final/README.md"
    put(root, source, b"public source")
    implementation = "final/experiment/baseline.py"
    put(root, implementation, b"# frozen synthetic code\n")
    analysis = {"complete": True, "missing_requests": [], "figures": [],
                "sources": [{"path": source, "bytes": 13, "sha256": package.digest(b"public source")}]}
    put(root, "final/report/analysis/analysis.json", package.json_bytes(analysis))
    freeze = {"source": {"baseline.py": package.digest((root / implementation).read_bytes())}}
    put(root, "final/evidence/source-freeze-v2.json", package.json_bytes(freeze))
    put(root, "final/evidence/interruptions/rush-session-01/recovery.json", b"{}")
    return package.collect_files(root, "public")


def test_public_readiness_retains_source_and_frozen_hash_gates_without_a_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "required_sources", lambda _: None)
    monkeypatch.setattr(package, "verify_v3_readiness", lambda *_: None)
    files = ready_public_fixture(tmp_path)
    package.verify_readiness(tmp_path, files, profile="public")
    with pytest.raises(package.PackageError, match="source is absent"):
        package.verify_readiness(tmp_path, [p for p in files if p != "final/README.md"], profile="public")
    with pytest.raises(package.PackageError, match="artifacts missing"):
        package.verify_readiness(tmp_path, files, profile="full")
    put(tmp_path, "final/README.md", b"altered")
    with pytest.raises(package.PackageError, match="analysis source changed"):
        package.verify_readiness(tmp_path, files, profile="public")
    put(tmp_path, "final/README.md", b"public source")
    put(tmp_path, "final/experiment/baseline.py", b"changed implementation")
    with pytest.raises(package.PackageError, match="frozen experimental source changed"):
        package.verify_readiness(tmp_path, files, profile="public")


def test_full_readiness_still_requires_actual_pdf_hash_and_visual_review(tmp_path, monkeypatch):
    from pypdf import PdfWriter

    monkeypatch.setattr(package, "required_sources", lambda _: None)
    monkeypatch.setattr(package, "verify_v3_readiness", lambda *_: None)
    ready_public_fixture(tmp_path)
    pdf = tmp_path / "final/report/Project_Final_Report.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(pdf)
    receipt = {"sha256": package.digest(pdf.read_bytes()), "bytes": pdf.stat().st_size,
               "layout_review": "pending_render_and_visual_inspection"}
    put(tmp_path, "final/report/build-result.json", package.json_bytes(receipt))
    files = package.collect_files(tmp_path, "full")
    with pytest.raises(package.PackageError, match="visual review"):
        package.verify_readiness(tmp_path, files)
    receipt["layout_review"] = "passed"
    put(tmp_path, "final/report/build-result.json", package.json_bytes(receipt))
    package.verify_readiness(tmp_path, files)
    receipt["sha256"] = "0" * 64
    put(tmp_path, "final/report/build-result.json", package.json_bytes(receipt))
    with pytest.raises(package.PackageError, match="receipt does not match"):
        package.verify_readiness(tmp_path, files)


def test_source_mutation_during_write_does_not_publish(tmp_path, monkeypatch):
    root = tmp_path / "source"
    put(root, "final/README.md")
    original = package.read_public
    reads = 0

    def mutate(root, name):
        nonlocal reads
        reads += 1
        if reads == 2:
            put(root, name, b"changed")
        return original(root, name)

    monkeypatch.setattr(package, "read_public", mutate)
    destination = tmp_path / "bundle.zip"
    with pytest.raises(package.PackageError, match="changed during"):
        package.write_archive(root, ["final/README.md"], destination)
    assert not destination.exists()


def test_same_root_dist_is_never_recursively_selected(tmp_path):
    put(tmp_path, "final/README.md")
    package.write_archive(tmp_path, ["final/README.md"], tmp_path / "final/dist/bundle.zip")
    assert package.collect_files(tmp_path) == ["final/README.md"]


def test_recovery_allowlist_is_narrow_and_never_reads_raw_diagnostics(tmp_path, monkeypatch):
    wanted = ['final/recovery/' + name for name in package.RECOVERY_CODE]
    wanted += ['final/evidence/recovery/' + name for name in package.RECOVERY_PROOFS | package.RECOVERY_RELEASE_PROOFS]
    wanted += [package.V3_ROOT + '/sequence/baseline/request-00/comparison.json',
               package.V3_ROOT + '/budget-observations.jsonl', package.V3_PILOT + '/budget-observations.jsonl',
               package.V3_PILOT + '/trial-01/pc-coverage-timeline/result.json']
    for name in wanted:
        put(tmp_path, name, b'{}')
    forbidden = ['final/evidence/recovery/model_2-diagnostic-01/probe-0.json',
                 'final/evidence/recovery/model_2-diagnostic-01/protocol.json',
                 'final/evidence/recovery/model_2-diagnostic-02/cost-ledger.json',
                 'final/evidence/recovery/unrelated/result.json', 'final/recovery/private.py',
                 'final/evidence/recovery/model_2-v3-pilot/trial-02/pc-coverage-timeline/result.json']
    for name in forbidden:
        put(tmp_path, name, b'not public')
    original = Path.read_bytes

    def guarded(path):
        assert path.relative_to(tmp_path).as_posix() not in forbidden
        return original(path)

    monkeypatch.setattr(Path, 'read_bytes', guarded)
    assert package.collect_files(tmp_path, 'public') == sorted(wanted)
    for name in forbidden:
        assert not package.allowed(name, 'public')
        assert not package.allowed(name, 'full')
        assert not package.allowed(name, 'code')
    assert not package.allowed(package.V3_ROOT + '/sequence/baseline/request-00/comparison.json', 'code')
    assert not package.allowed('final/evidence/recovery/independent-audit-v3.json', 'code')
    assert package.allowed(package.V3_ROOT + '/protocol.json', 'code')


def test_code_profile_contains_complete_bounded_pilot_and_accounting_fixtures(tmp_path):
    required = {'final/evidence/recovery/accounting-v3-final.json'}
    required |= {package.V3_PILOT + '/' + name for name in
                 ('protocol.json', 'batch.json', 'cost-ledger.json', 'budget-observations.jsonl')}
    required |= {f'{package.V3_PILOT}/trial-01/{plugin}/{name}' for plugin in package.PLUGINS for name in
                 ('result.json', 'supplementary.json', 'input.json', 'model-calls.json', 'events.jsonl', 'prompt.json')}
    excluded = {package.V3_PILOT + '/trial-01/pc-coverage-timeline/' + name for name in
                ('state.json', 'agent.json', 'runtime.log', 'workspace/data.json', 'history/value.json')}
    excluded |= {'final/evidence/recovery/independent-audit-v3.json',
                 package.V3_ROOT + '/sequence/baseline/request-00/result.json'}
    for name in required | excluded:
        put(tmp_path, name, b'{}')
    assert set(package.collect_files(tmp_path, 'code')) == required


def test_inventory_refuses_each_missing_pilot_or_accounting_fixture():
    # A synthetic portable inventory: no real model records or package build.
    files = {'final/' + name for name in package.TOP_FILES}
    files |= {'final/experiment/' + name for name in package.EXPERIMENT_NAMES}
    files |= {'final/recovery/' + name for name in package.RECOVERY_CODE}
    files |= {'final/evidence/recovery/' + name for name in package.RECOVERY_PROOFS}
    files |= {'final/datasets/manifest.json', 'final/datasets/oracle/answers.jsonl', 'artifacts/evidence/summary.json',
              'final/evidence/comparison/model_1-v2/protocol.json',
              'final/evidence/comparison/model_2-v2/protocol.json',
              'final/evidence/comparison/model_2-v2/cost-ledger.json',
              'final/evidence/interruptions/rush-session-01/interruption.json', package.V3_ROOT + '/protocol.json'}
    fixtures = {'final/evidence/recovery/accounting-v3-final.json'}
    fixtures |= {package.V3_PILOT + '/' + name for name in
                 ('protocol.json', 'batch.json', 'cost-ledger.json', 'budget-observations.jsonl')}
    for plugin in package.PLUGINS:
        files |= {f'plugins/{plugin}/{name}' for name in
                  ('nanoagent.yaml', 'contract.py', 'pyproject.toml', 'uv.lock', '.env')}
        files.add(f'plugins/{plugin}/src/nanoagent_{plugin.replace("-", "_")}.egg-info/PKG-INFO')
        files |= {f'artifacts/evidence/{plugin}/{name}' for name in
                  ('summary.json', 'pytest.xml', 'pytest.log', 'mutations.json', 'source-sha256.json')}
        files |= {f'artifacts/evidence/{plugin}/run-{i}.json' for i in range(package.RUN_COUNTS[plugin])}
        files |= {f'final/evidence/task0-app/0.1.0/{plugin}/{name}' for name in
                  ('input.json', 'session.json', 'events.jsonl', 'verification.json')}
        fixtures |= {f'{package.V3_PILOT}/trial-01/{plugin}/{name}' for name in
                     ('result.json', 'supplementary.json', 'input.json', 'model-calls.json', 'events.jsonl', 'prompt.json')}
    for index in range(32):
        files |= {f'final/evidence/comparison/model_2-v2/synthetic/request-{index}/{name}' for name in
                  ('comparison.json', 'input.json', 'events.jsonl', 'model-calls.json', 'result.json')}
    files |= fixtures
    package.required_sources(files)
    for missing in fixtures:
        with pytest.raises(package.PackageError, match='required portable source/fixture missing') as failure:
            package.required_sources(files - {missing})
        assert missing in str(failure.value)


def v3_fixture(root):
    """Synthetic protocol/files only; these are never used as experimental results."""
    def save(name, value):
        return put(root, name, package.json_bytes(value))

    def canonical(value):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()

    profile = {'id': 'synthetic-compatibility/v1', 'suffix': '\n\nSynthetic completion instruction.'}
    profile['sha256'] = package.digest(profile['suffix'].encode())
    for name in package.EXPERIMENT_NAMES:
        content = '# synthetic frozen fixture\n'
        if name == 'baseline.py':
            content += f'COMPATIBILITY_SUFFIX = {profile["suffix"]!r}\nPROMPT_PROFILE = {{"id": {profile["id"]!r}}}\n'
        put(root, 'final/recovery/v3/' + name, content.encode())
    source = {name: package.digest((root / 'final/recovery/v3' / name).read_bytes())
              for name in package.EXPERIMENT_NAMES}
    old_freeze = save('final/evidence/source-freeze-v2.json', {'source': {'old.py': '0' * 64}})
    settings_file = save('final/experiment/exploration.json', {'settings': {'max_tokens': 8}})
    settings = {'max_tokens': 8}
    cases, controls, paired, cold = [], [], [], []
    for plugin in package.PLUGINS:
        for trial in range(5):
            pair = []
            for variant in ('A', 'changed'):
                case_id = f'{plugin}.{trial}.{variant}'
                cases.append({'case_id': case_id, 'plugin': plugin, 'task': 'synthetic-task',
                              'family': 'synthetic', 'arguments': {'value': case_id}})
                pair.append(case_id)
            paired.append({'model_slot': 'model_2', 'sequence_id': f'model_2.{plugin}.t{trial}',
                           'trial': trial, 'case_ids': [pair[0], pair[0], pair[1], pair[1]],
                           'roles': ['cold', 'exact_repeat', 'changed', 'changed_repeat']})
        case_id = plugin + '.control'
        controls.append({'case_id': case_id, 'plugin': plugin, 'task': 'synthetic-task',
                         'family': 'synthetic', 'arguments': {'value': case_id}})
        cold.append({'model_slot': 'model_2', 'sequence_id': f'model_2.{plugin}.control',
                     'case_ids': [case_id], 'roles': ['fresh']})
    plan = {'paired_sequences': paired, 'zero_repeat_controls': cold}
    for name, values in [('evaluation.jsonl', cases), ('controls.jsonl', controls)]:
        put(root, 'final/datasets/' + name, b'\n'.join(canonical(value) for value in values) + b'\n')
    save('final/datasets/plan.json', plan)
    dataset_files = {name: {'sha256': package.digest((root / 'final/datasets' / name).read_bytes()),
                            'bytes': (root / 'final/datasets' / name).stat().st_size}
                     for name in ['evaluation.jsonl', 'controls.jsonl', 'plan.json']}
    manifest = save('final/datasets/manifest.json', {'files': dataset_files})
    preflight = save('final/evidence/recovery/runtime-preflight.json', {'success': True, 'model_calls': 0})
    mechanics = save('final/evidence/recovery/compatibility-mcp-check.json',
                     {'success': True, 'real_provider_calls': 0, 'real_mcp': True, 'real_independent_verifier': True})
    common = {'prompt_profile': profile, 'settings': settings, 'model': 'google/gemini-2.5-flash-lite',
              'execution_environment': 'independent_openrouter_api', 'original_harness': {'version': 'synthetic'}}
    pilot_cases = [{'case_id': plugin, 'plugin': plugin, 'arguments': {'pilot': plugin}} for plugin in package.PLUGINS]
    pilot_path = save(package.V3_PILOT + '/protocol.json',
                      {**common, 'source_files': source, 'config_sha256': package.digest(settings_file.read_bytes()),
                       'cases': pilot_cases})
    for case in pilot_cases:
        folder = package.V3_PILOT + '/trial-01/' + case['case_id']
        result = {**common, 'success': False, 'failure_stage': 'model_request', 'model_calls': 0}
        save(folder + '/result.json', result)
        save(folder + '/supplementary.json', result)
        save(folder + '/input.json', case['arguments'])
        save(folder + '/model-calls.json', [])
        put(root, folder + '/events.jsonl', b'')
        save(folder + '/prompt.json', {'system': 'Synthetic prompt' + profile['suffix']})
    protocol = {**common, 'model_slot': 'model_2', 'dataset_files': dataset_files,
                'dataset_manifest_sha256': package.digest(manifest.read_bytes()), 'plan_sha256': package.digest(canonical(plan)),
                'controller_sha256': source['comparison.py'], 'baseline_sha256': source['baseline.py'],
                'history_sha256': source['history.py'], 'independent_gateway_sha256': source['openrouter_gateway.py'],
                'sources': {plugin: '7' * 64 for plugin in package.PLUGINS}}
    save(package.V3_ROOT + '/protocol.json', protocol)
    save(package.V3_FREEZE, {'schema': 'policycheck.source-freeze/v3', 'source_root': 'final/recovery/v3',
                           'source': source, 'prompt_profile': profile, 'dataset_files': dataset_files,
                           'dataset_manifest_sha256': protocol['dataset_manifest_sha256'],
                           'settings_file': 'final/experiment/exploration.json',
                           'settings_file_sha256': package.digest(settings_file.read_bytes()),
                           'pilot_protocol_sha256': package.digest(pilot_path.read_bytes()),
                           'compatibility_check_sha256': package.digest(mechanics.read_bytes()),
                           'runtime_preflight_sha256': package.digest(preflight.read_bytes()),
                           'old_v2_freeze_sha256': package.digest(old_freeze.read_bytes())})
    lookup = {case['case_id']: case for case in cases + controls}
    records = []
    for kind, sequences in [('matched', paired), ('zero_repeat', cold)]:
        for sequence in sequences:
            for arm in ('baseline', 'modified'):
                for index, case_id in enumerate(sequence['case_ids']):
                    case = lookup[case_id]
                    folder = f'{package.V3_ROOT}/{sequence["sequence_id"]}/{arm}/request-{index:02d}'
                    record = {**common, 'sequence_id': sequence['sequence_id'], 'sequence_kind': kind, 'arm': arm,
                              'request_index': index, 'case_id': case_id, 'plugin': case['plugin'], 'task': case['task'],
                              'trial': sequence.get('trial', 0), 'request_role': sequence['roles'][index], 'family': case['family'],
                              'plugin_source_sha256': '7' * 64, 'input_sha256': package.digest(canonical(case['arguments'])),
                              'settings_sha256': package.digest(canonical(settings)), 'success': False,
                              'failure_stage': 'model_request', 'history_hit': False, 'model_calls': 0,
                              'output': None, 'verdict': None, 'usage': {}}
                    save(folder + '/comparison.json', record)
                    save(folder + '/result.json', record)
                    save(folder + '/input.json', case['arguments'])
                    save(folder + '/model-calls.json', [])
                    put(root, folder + '/events.jsonl', b'')
                    save(folder + '/prompt.json', {'system': 'Synthetic prompt' + profile['suffix']})
                    records.append({'evidence_path': folder + '/comparison.json'})
    analysis = {'request_count': 420, 'requests': records + [{'evidence_path': 'old-collection'}] * 210,
                'sources': [{'path': item['evidence_path']} for item in records] + [{'path': package.V3_ROOT + '/protocol.json'}]}
    return package.collect_files(root, 'public'), analysis


def test_v3_readiness_requires_complete_identity_but_allows_recorded_failures(tmp_path):
    files, analysis = v3_fixture(tmp_path)
    package.verify_v3_readiness(tmp_path, files, analysis)
    assert sum(name.endswith('/comparison.json') for name in files) == 210
    assert not any('model_2-diagnostic' in name for name in files)


@pytest.mark.parametrize('mutation,expected', [
    ('missing_position', 'exactly all 210'), ('extra_position', 'exactly all 210'),
    ('analysis_missing_position', 'absent from analyzed'), ('analysis_missing_collection', 'both complete'),
    ('frozen_code', 'frozen source changed'), ('profile_sha', 'prompt suffix hash'),
    ('profile_source', 'prompt profile differs from source'), ('dataset_bytes', 'public dataset bytes changed'),
    ('old_freeze', 'old v2 freeze identity'), ('protocol_source', 'protocol source hashes'),
    ('protocol_profile', 'prompt/settings differ'), ('input', 'input/settings hash'),
    ('record_profile', 'request identity mismatch'), ('calls', 'model-call evidence'),
    ('prompt', 'actual prompt lacks'), ('failure_without_stage', 'failure stage'),
    ('missing_pilot_result', 'required artifact missing'), ('pilot_proof', 'freeze proof changed'),
])
def test_v3_readiness_rejects_missing_or_drifting_evidence(tmp_path, mutation, expected):
    files, analysis = v3_fixture(tmp_path)
    first = next(name for name in files if name.startswith(package.V3_ROOT + '/') and name.endswith('/comparison.json'))
    folder = str(Path(first).parent)
    freeze = json.loads((tmp_path / package.V3_FREEZE).read_text())

    def edit(name, key, value):
        content = json.loads((tmp_path / name).read_text())
        content[key] = value
        put(tmp_path, name, package.json_bytes(content))

    if mutation == 'missing_position':
        files.remove(first)
    elif mutation == 'extra_position':
        files.append(package.V3_ROOT + '/unplanned/baseline/request-00/comparison.json')
    elif mutation == 'analysis_missing_position':
        analysis['sources'] = [source for source in analysis['sources'] if source['path'] != first]
    elif mutation == 'analysis_missing_collection':
        analysis['requests'] = analysis['requests'][:210]
        analysis['request_count'] = 210
    elif mutation == 'frozen_code':
        put(tmp_path, 'final/recovery/v3/history.py', b'changed')
    elif mutation in {'profile_sha', 'profile_source'}:
        freeze['prompt_profile']['sha256'] = '0' * 64
        if mutation == 'profile_source':
            freeze['prompt_profile']['suffix'] = 'different shared prompt'
            freeze['prompt_profile']['sha256'] = package.digest(freeze['prompt_profile']['suffix'].encode())
        put(tmp_path, package.V3_FREEZE, package.json_bytes(freeze))
    elif mutation == 'dataset_bytes':
        put(tmp_path, 'final/datasets/evaluation.jsonl', b'{}\n')
    elif mutation == 'old_freeze':
        put(tmp_path, 'final/evidence/source-freeze-v2.json', b'{}\n')
    elif mutation == 'protocol_source':
        edit(package.V3_ROOT + '/protocol.json', 'baseline_sha256', '0' * 64)
    elif mutation == 'protocol_profile':
        edit(package.V3_ROOT + '/protocol.json', 'prompt_profile', {})
    elif mutation == 'input':
        put(tmp_path, folder + '/input.json', b'{}')
    elif mutation == 'record_profile':
        edit(first, 'prompt_profile', {})
    elif mutation == 'calls':
        edit(first, 'model_calls', 1)
    elif mutation == 'prompt':
        edit(folder + '/prompt.json', 'system', 'unadjusted original')
    elif mutation == 'failure_without_stage':
        edit(first, 'failure_stage', None)
    elif mutation == 'missing_pilot_result':
        files.remove(package.V3_PILOT + '/trial-01/pc-coverage-timeline/result.json')
    elif mutation == 'pilot_proof':
        edit(package.V3_PILOT + '/protocol.json', 'trial', 99)
    with pytest.raises(package.PackageError, match=expected):
        package.verify_v3_readiness(tmp_path, files, analysis)


def test_release_readiness_cannot_silently_skip_v3(tmp_path, monkeypatch):
    monkeypatch.setattr(package, 'required_sources', lambda _: None)
    files = ready_public_fixture(tmp_path)
    with pytest.raises(package.PackageError, match='v3 required artifact missing'):
        package.verify_readiness(tmp_path, files, profile='public')


def test_v3_hit_requires_matching_verification_without_demanding_a_model_trace(tmp_path):
    files, analysis = v3_fixture(tmp_path)
    first = next(name for name in files if name.startswith(package.V3_ROOT + '/')
                 and name.endswith('/modified/request-01/comparison.json'))
    folder = str(Path(first).parent)
    record = json.loads((tmp_path / first).read_text())
    verdict = {'valid': True, 'score': 1.0}
    record.update(success=True, history_hit=True, failure_stage=None, output={'synthetic': 'verified'}, verdict=verdict)
    put(tmp_path, first, package.json_bytes(record))
    put(tmp_path, folder + '/result.json', package.json_bytes(record))
    put(tmp_path, folder + '/hit-verification.json', package.json_bytes(verdict))
    files.append(folder + '/hit-verification.json')
    files.remove(folder + '/events.jsonl')
    files.remove(folder + '/prompt.json')
    package.verify_v3_readiness(tmp_path, files, analysis)
    put(tmp_path, folder + '/hit-verification.json', package.json_bytes({'valid': False, 'score': 0}))
    with pytest.raises(package.PackageError, match='hit lacks matching verification'):
        package.verify_v3_readiness(tmp_path, files, analysis)


def test_v3_retains_zero_call_setup_failure_without_fabricating_prompt(tmp_path):
    files, analysis = v3_fixture(tmp_path)
    first = next(name for name in files if name.startswith(package.V3_ROOT + '/') and name.endswith('/comparison.json'))
    folder = str(Path(first).parent)
    record = json.loads((tmp_path / first).read_text())
    record['failure_stage'] = 'runtime_import'
    put(tmp_path, first, package.json_bytes(record))
    put(tmp_path, folder + '/result.json', package.json_bytes(record))
    files.remove(folder + '/prompt.json')
    package.verify_v3_readiness(tmp_path, files, analysis)
    record['failure_stage'] = 'model_request'
    put(tmp_path, first, package.json_bytes(record))
    put(tmp_path, folder + '/result.json', package.json_bytes(record))
    with pytest.raises(package.PackageError, match='prompt evidence missing'):
        package.verify_v3_readiness(tmp_path, files, analysis)
