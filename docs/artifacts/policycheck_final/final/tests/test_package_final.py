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
