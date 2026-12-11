"""Offline cache safety checks; fake callbacks here are NOT model experiments."""

from __future__ import annotations

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from final.experiment.history import (
    FORMAT,
    TASKS,
    HistoryIdentity,
    InvalidCachedOutput,
    VerifiedHistory,
    canonical_json,
)

ROOT = Path(__file__).resolve().parents[2]
PASS = {"valid": True, "score": 1}
FAIL = {"valid": False, "score": 0}


@pytest.fixture
def identity():
    return HistoryIdentity(
        "pc-claim-allocation", "allocate-claims", {"cents": 1}, "a" * 64,
        "example/model-version", {"temperature": 0, "max_tokens": 4096}, "test-harness-v1",
    )


def lookup(cache, identity, output=None):
    return cache.lookup(identity, validate_input=lambda: PASS,
                        verify_output=lambda candidate: PASS if candidate == output else FAIL)


def entry(cache, identity):
    return cache.directory / f"{identity.key}.json"


@pytest.mark.parametrize("plugin,task", TASKS.items())
def test_audited_task_allowlist(identity, plugin, task):
    assert replace(identity, plugin_id=plugin, task_id=task).document()["task_id"] == task


@pytest.mark.parametrize("changes", [
    {"plugin_id": "unknown"}, {"task_id": "allocate-claims-local"},
    {"task_id": "resolve-coverage"}, {"source_digest": "a" * 63},
    {"source_digest": "A" * 64}, {"model": " "}, {"harness_version": ""},
])
def test_invalid_identity_rejected(identity, changes):
    with pytest.raises(ValueError):
        replace(identity, **changes)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), {1: "value"}, (1, 2), b"bytes"])
def test_non_json_values_rejected(identity, value):
    with pytest.raises((TypeError, ValueError)):
        replace(identity, arguments={"bad": value})


def test_canonicalization_preserves_types_order_and_unicode(identity):
    a = replace(identity, arguments={"a": 1, "b": True, "list": [1, 2], "text": "é"})
    b = replace(identity, arguments={"text": "é", "list": [1, 2], "b": True, "a": 1})
    assert a.key == b.key
    for changes in ({"a": True}, {"a": 1.0}, {"list": [2, 1]}, {"text": "e\u0301"}):
        assert replace(a, arguments={**a.arguments, **changes}).key != a.key


def test_identity_is_an_immutable_snapshot(identity):
    before = identity.key
    identity.arguments["cents"] = 2
    identity.settings["temperature"] = 1
    assert identity.key == before
    assert identity.document()["arguments"]["cents"] == 1
    assert identity.document()["settings"]["temperature"] == 0


def test_disabled_mode_does_not_read_or_write_cache(tmp_path, identity):
    cache = VerifiedHistory(tmp_path / "disabled")
    calls = []
    result = cache.lookup(identity, validate_input=lambda: calls.append("input") or PASS,
                          verify_output=lambda value: pytest.fail("must not inspect cache"))
    assert not result.hit and result.reason == "disabled"
    assert calls == ["input"]
    assert not cache.store(identity, {"value": 1}, PASS).stored
    assert not cache.directory.exists()


@pytest.mark.parametrize("enabled", [False, True])
def test_invalid_input_rejected_before_any_lookup(tmp_path, identity, enabled):
    cache = VerifiedHistory(tmp_path / "cache", enabled=enabled)
    with pytest.raises(ValueError, match="input failed"):
        cache.lookup(identity, validate_input=lambda: FAIL, verify_output=lambda value: PASS)
    assert not cache.directory.exists()


@pytest.mark.parametrize("verdict", [FAIL, {"valid": 1, "score": 1}, {"valid": True, "score": True},
                                      {"valid": True, "score": 0.5}, {"valid": True}, None])
def test_failed_or_partial_result_is_never_stored(tmp_path, identity, verdict):
    cache = VerifiedHistory(tmp_path / "cache", enabled=True)
    assert cache.store(identity, {"value": 1}, verdict).reason == "verifier_rejected"
    assert not cache.directory.exists()


def test_hit_uses_fresh_verifier_and_never_stored_verdict(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True)
    output = {"value": 2}
    assert lookup(cache, identity).reason == "absent"
    assert cache.store(identity, output, PASS).stored
    assert set(json.loads(entry(cache, identity).read_text())) == {"identity", "output"}
    calls = []
    result = cache.lookup(identity, validate_input=lambda: PASS,
                          verify_output=lambda got: calls.append(got) or PASS)
    assert result.hit and result.reason == "verified_hit"
    assert calls == [output]
    assert result.verdict is PASS
    assert result.lookup_s >= result.verifier_s >= 0


@pytest.mark.parametrize("changes", [
    {"arguments": {"cents": 2}}, {"source_digest": "b" * 64},
    {"model": "other/model-version"}, {"settings": {"temperature": 1}},
    {"harness_version": "test-harness-v2"},
    {"plugin_id": "pc-payment-ledger", "task_id": "reconcile-ledger"},
])
def test_changed_input_source_model_settings_or_task_misses(tmp_path, identity, changes):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"value": 1}, PASS)
    assert lookup(cache, replace(identity, **changes), {"value": 1}).reason == "absent"


def test_copied_entry_under_wrong_hash_is_rejected(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"value": 1}, PASS)
    other = replace(identity, arguments={"cents": 99})
    entry(cache, other).write_bytes(entry(cache, identity).read_bytes())
    assert lookup(cache, other, {"value": 1}).reason == "identity_mismatch"


def test_semantic_corruption_is_rejected_then_valid_replacement_hits(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"value": 1}, PASS)
    document = json.loads(entry(cache, identity).read_text())
    document["output"]["value"] = 999
    entry(cache, identity).write_text(json.dumps(document))
    assert lookup(cache, identity, {"value": 1}).reason == "verifier_rejected"
    # A real caller executes the unchanged model runner here. This is only a storage unit test.
    cache.store(identity, {"value": 1}, PASS)
    assert lookup(cache, identity, {"value": 1}).hit


@pytest.mark.parametrize("raw", ["{", '{"a":1,"a":2}', '{"value":NaN}', "\ud800"])
def test_malformed_entries_are_rejected(tmp_path, identity, raw):
    cache = VerifiedHistory(tmp_path, enabled=True)
    lookup(cache, identity)
    entry(cache, identity).write_bytes(raw.encode("utf-8", errors="surrogatepass"))
    assert lookup(cache, identity).reason == "corrupt_entry"


def test_stored_verdict_cannot_override_output_check(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"value": 1}, PASS)
    document = json.loads(entry(cache, identity).read_text())
    document["verdict"] = PASS
    entry(cache, identity).write_text(json.dumps(document))
    assert lookup(cache, identity, {"value": 1}).reason == "invalid_entry"


def test_output_contract_exception_is_observable_miss(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"wrong_field": 1}, PASS)

    def verifier(_):
        raise InvalidCachedOutput("missing typed field")

    result = cache.lookup(identity, validate_input=lambda: PASS, verify_output=verifier)
    assert not result.hit and result.reason == "invalid_output"


def test_unexpected_verifier_failure_is_not_disguised_as_success(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"value": 1}, PASS)

    def verifier(_):
        raise RuntimeError("verifier infrastructure failed")

    with pytest.raises(RuntimeError, match="infrastructure"):
        cache.lookup(identity, validate_input=lambda: PASS, verify_output=verifier)


def test_size_bound_and_non_object_output(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True, max_entry_bytes=10)
    assert cache.store(identity, {"value": 1}, PASS).reason == "oversized_entry"
    assert cache.store(identity, [], PASS).reason == "invalid_output"
    lookup(cache, identity)
    entry(cache, identity).write_text("x" * 11)
    assert lookup(cache, identity).reason == "oversized_entry"


def test_capacity_is_bounded_without_deleting_unrelated_files(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True, max_entries=2)
    unrelated = tmp_path / "keep.txt"
    unrelated.write_text("keep")
    identities = [replace(identity, arguments={"cents": n}) for n in range(3)]
    for item in identities:
        cache.store(item, {"value": 1}, PASS)
    assert len(list(tmp_path.glob("*.json"))) == 2
    assert lookup(cache, identities[0]).reason == "absent"
    assert lookup(cache, identities[-1], {"value": 1}).hit
    assert unrelated.read_text() == "keep"


def test_concurrent_writes_remain_atomic_and_bounded(tmp_path, identity):
    cache = VerifiedHistory(tmp_path, enabled=True, max_entries=8)
    identities = [replace(identity, arguments={"cents": n}) for n in range(24)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda item: cache.store(item, {"value": 1}, PASS), identities))
    assert all(result.stored for result in results)
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 8
    assert all(json.loads(file.read_text())["identity"]["format"] == FORMAT for file in files)
    assert not list(tmp_path.glob(".pending-*"))


def test_atomic_write_failure_preserves_previous_result(tmp_path, identity, monkeypatch):
    cache = VerifiedHistory(tmp_path, enabled=True)
    cache.store(identity, {"value": 1}, PASS)

    def fail_replace(*_):
        raise OSError("simulated disk failure")

    monkeypatch.setattr("final.experiment.history.os.replace", fail_replace)
    with pytest.raises(OSError, match="disk failure"):
        cache.store(identity, {"value": 2}, PASS)
    assert lookup(cache, identity, {"value": 1}).hit
    assert not list(tmp_path.glob(".pending-*"))


def test_symlinks_are_not_followed(tmp_path, identity):
    cache = VerifiedHistory(tmp_path / "cache", enabled=True)
    lookup(cache, identity)
    target = tmp_path / "outside.json"
    target.write_text("private unrelated content")
    entry(cache, identity).symlink_to(target)
    assert lookup(cache, identity).reason == "unsafe_entry"
    link_dir = tmp_path / "link"
    link_dir.symlink_to(tmp_path / "cache", target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        lookup(VerifiedHistory(link_dir, enabled=True), identity)
    assert target.read_text() == "private unrelated content"


@pytest.mark.parametrize("plugin,task", TASKS.items())
def test_all_five_real_independent_verifiers_reject_cache_corruption(tmp_path, plugin, task):
    from nanoagent.plugin.manifest import load_manifest
    from nanoagent.plugin.verifier import verify_input, verify_task

    case = json.loads((ROOT / "artifacts" / "evidence" / plugin / "run-0.json").read_text())
    manifest = load_manifest(ROOT / "plugins" / plugin)
    input_value, output = case["arguments"], case["expected"]
    identity = HistoryIdentity(plugin, task, input_value, "a" * 64, "offline-verifier-test", {}, "test")
    cache = VerifiedHistory(tmp_path, enabled=True)
    workspace = tmp_path / "verifier-workspace"
    workspace.mkdir()
    def validate():
        return verify_input(manifest, manifest.task(task).tools[0], input_value)

    def verifier(made):
        return verify_task(manifest, task, input_value, made, None, workspace)
    verdict = verifier(output)
    assert verdict.valid and cache.store(identity, output, verdict).stored
    assert cache.lookup(identity, validate_input=validate, verify_output=verifier).hit
    record = json.loads(entry(cache, identity).read_text())
    corrupt = copy.deepcopy(record["output"])
    if plugin == "pc-coverage-timeline":
        corrupt["resolutions"][0]["claim_id"] = "forged"
    elif plugin == "pc-claim-allocation":
        # Same output shape; alter a cent in the first nested numeric result.
        def change_cent(value):
            for key, child in value.items():
                if type(child) is int:
                    value[key] = child + 1
                    return True
                if isinstance(child, dict) and change_cent(child):
                    return True
                if isinstance(child, list):
                    for item in child:
                        if isinstance(item, dict) and change_cent(item):
                            return True
            return False
        assert change_cent(corrupt)
    elif plugin == "pc-payment-ledger":
        corrupt["balances"][0]["claim_id"] = "forged"
    elif plugin == "pc-evidence-audit":
        corrupt["findings"][0]["fact_id"] = "forged"
    else:
        corrupt["rerun_ids"] = []
    record["output"] = corrupt
    entry(cache, identity).write_text(canonical_json(record))
    checked = cache.lookup(identity, validate_input=validate, verify_output=verifier)
    assert not checked.hit and checked.reason == "verifier_rejected"
