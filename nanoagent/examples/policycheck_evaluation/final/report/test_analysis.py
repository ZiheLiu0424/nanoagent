"""Unit/retained-source checks, never experimental measurements or model calls."""

import copy
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "final/tools" / (name + ".py"))
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


A = module("analyze_results")
B = module("build_final_report")


def test_unknown_usage_never_becomes_zero_or_partial_sum():
    calls = [{"usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12, "cached_tokens": 0}},
             {"usage": None}]
    usage = A.usage_from_calls(calls)
    assert usage["prompt_tokens"] == {"value": None, "known_sum": 10, "missing_calls": 1}
    assert usage["cached_tokens"] == {"value": None, "known_sum": 0, "missing_calls": 1}
    assert A.known_total([12, None]) is None
    assert A.usage_from_calls([])["total_tokens"] == {"value": 0, "known_sum": 0, "missing_calls": 0}


def test_statistics_distinguish_sample_sd_from_single_observation():
    assert A.stats([10, 20])["sample_sd"] == pytest.approx(7.0710678118654755)
    assert A.stats([10])["sample_sd"] is None
    assert A.stats([None, 20]) == {"n": 1, "missing": 1, "mean": 20, "sample_sd": None, "min": 20, "max": 20}


def synthetic_record(arm, index, tokens, success=True):
    # Deliberately synthetic unit fixture; never written into final/evidence.
    usage = A.usage_from_calls([{"usage": {field: tokens for field in A.FIELDS}}])
    return {"model": "unit-test-model", "plugin": "pc-recheck-planner", "sequence_kind": "matched",
            "sequence_id": "unit-sequence", "trial": 0, "family": "small", "arm": arm,
            "request_role": ("cold", "exact_repeat", "changed", "changed_repeat")[index],
            "success": success, "history_hit": arm == "modified" and index % 2 == 1,
            "wall_s": 1.0, "model_calls": 1 if tokens else 0, "usage": usage}


def test_failed_requests_and_warmup_stay_in_sequence_totals():
    records = [synthetic_record("baseline", i, 10, i != 2) for i in range(4)]
    records += [synthetic_record("modified", i, 10 if i % 2 == 0 else 0) for i in range(4)]
    episodes, groups, roles = A.aggregate(records)
    baseline = next(e for e in episodes if e["arm"] == "baseline")
    assert baseline["requests"] == 4 and baseline["successes"] == 3 and baseline["total_tokens"] == 40
    assert groups[0]["paired_percent_reduction"]["total_tokens"]["mean"] == 50
    assert len(roles) == 8


def test_missing_token_field_makes_whole_sequence_unknown():
    records = [synthetic_record("baseline", i, 10) for i in range(4)]
    records[2]["usage"]["total_tokens"]["value"] = None
    episodes, groups, _ = A.aggregate(records)
    assert episodes[0]["total_tokens"] is None
    assert groups[0]["arms"]["baseline"]["metrics"]["total_tokens"]["missing"] == 1


def test_execution_environments_cannot_be_pooled_in_a_paired_comparison():
    records = [synthetic_record("baseline", i, 10) for i in range(4)]
    records += [synthetic_record("modified", i, 10 if i % 2 == 0 else 0) for i in range(4)]
    for record in records:
        record["execution_environment"] = "rush_harness_terminal" if record["arm"] == "baseline" else "local_direct_openrouter"
    with pytest.raises(ValueError, match="across execution environments"):
        A.aggregate(records)


def test_final_builder_refuses_partial_or_empty_analysis():
    with pytest.raises(ValueError, match="complete audited"):
        B.check_analysis({"schema": "policycheck.final-analysis/v1", "complete": False})
    with pytest.raises(ValueError, match="empty/incomplete"):
        B.check_analysis({"schema": "policycheck.final-analysis/v1", "complete": True, "requests": []})


def test_final_builder_rejects_changed_source(tmp_path):
    source = tmp_path / "proof.json"
    source.write_text("{}")
    analysis = {"schema": "policycheck.final-analysis/v1", "complete": True,
                "requests": [{}], "request_count": 1, "missing_requests": [], "sources": [A.file_record(source)]}
    B.check_analysis(analysis)
    source.write_text('{"altered":true}')
    with pytest.raises(ValueError, match="evidence changed"):
        B.check_analysis(analysis)


def test_task0_is_rederived_from_actual_app_traces():
    rows, sources = A.audit_task0(ROOT / "final/evidence/task0-app")
    assert len(rows) == 5 and {r["plugin"] for r in rows} == set(A.PLUGIN_LABELS)
    assert all(r["phase"] == "final_task0_unmodified_app" and r["model_calls"] > 0 for r in rows)
    assert sum(r["input_tokens"] for r in rows) == 49345
    assert sum(r["output_tokens"] for r in rows) == 5954
    assert len(sources) == 20


def test_duplicate_json_keys_and_nonfinite_measurements_rejected(tmp_path):
    source = tmp_path / "ambiguous.json"
    source.write_text('{"success": true, "success": false}')
    with pytest.raises(ValueError, match="duplicate JSON"):
        A.read(source)
    source.write_text('{"wall_s": NaN}')
    with pytest.raises(ValueError, match="non-finite"):
        A.read(source)


def test_request_cannot_claim_success_without_real_trace_and_verification(tmp_path):
    # No provider call; this isolated unit fixture tests the audit boundary only.
    arguments = {"nodes": [], "changed_fields": []}
    output = {"rerun_ids": [], "reused_ids": [], "execution_order": []}
    verdict = {"valid": True, "score": 1, "message": "unit", "details": {}}
    settings = {"temperature": 0}
    record = {"case_id": "unit", "plugin": "pc-recheck-planner", "task": "plan-rechecks",
              "input_sha256": A.digest(arguments), "settings": settings, "settings_sha256": A.digest(settings),
              "plugin_source_sha256": "unit-source", "original_harness": {"version": "unit"},
              "model": "unit-model", "model_calls": 0, "usage": A.usage_from_calls([]),
              "success": True, "history_hit": True, "arm": "modified", "wall_s": 0.1,
              "output": output, "verdict": verdict}
    protocol = {"model": "unit-model", "settings": settings, "sources": {"pc-recheck-planner": "unit-source"},
                "original_harness": {"version": "unit"}}
    cases = {"unit": {"arguments": arguments, "plugin": "pc-recheck-planner", "task": "plan-rechecks"}}
    for name, value in (("comparison.json", record), ("input.json", arguments), ("model-calls.json", []),
                        ("hit-verification.json", verdict)):
        (tmp_path / name).write_text(json.dumps(value))
    path = tmp_path / "comparison.json"
    with pytest.raises(ValueError, match="fresh deterministic"):
        A.verify_request(path, protocol, cases, lambda case, candidate: False)
    changed = copy.deepcopy(record)
    changed["model_calls"] = 1
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="model-call count"):
        A.verify_request(path, protocol, cases, lambda case, candidate: True)


def test_incomplete_actual_probe_stays_separate_and_preserves_all_failures():
    # Audit retained real files offline; this is not a rerun or a model call.
    data = ROOT / "final/datasets"
    cases = {r["case_id"]: r for name in ("evaluation.jsonl", "controls.jsonl")
             for r in [json.loads(line) for line in (data / name).read_text().splitlines() if line]}
    def unexpected_verifier(case, output):
        pytest.fail("the retained interrupted probe has no submitted output to verify")
    probe, sources = A.audit_incomplete_probe(ROOT / "final/evidence/comparison/model_2-v2", data, cases,
                                             unexpected_verifier)
    assert probe["include_in_primary_comparison"] is False
    assert (probe["planned"], probe["observed"], probe["unexecuted"]) == (210, 32, 178)
    assert len(probe["requests"]) == 32 and len(probe["missing_positions"]) == 178
    assert (probe["successes"], probe["history_hits"], probe["model_calls"]) == (0, 0, 90)
    assert probe["failure_stages"] == {"model_request": 19, "missing_submission": 12, "model_admission": 1}
    assert [r["model_calls"] for r in probe["arms"]] == [44, 46]
    assert probe["calls_without_complete_token_usage"] == 23
    assert len(probe["admission_rejections"]) == 1
    assert probe["cost_observation"]["latest_snapshot"]["usage_usd"] == "0.05097609"
    assert len(sources) >= 32 * 5


def test_interrupted_attempt_uses_actual_events_and_keeps_unknown_usage():
    interruptions, sources = A.audit_interruptions(ROOT / "final/evidence/interruptions")
    record = next(r for r in interruptions if r["sequence_id"] == "model_1.pc-coverage-timeline.t2")
    assert (record["started_model_calls"], record["finished_model_calls"], record["unfinished_model_calls"]) == (2, 1, 1)
    assert record["usage"]["total_tokens"] == {"value": None, "known_sum": 4687, "missing_calls": 1}
    assert record["usage"]["prompt_tokens"]["known_sum"] == 3285
    assert record["usage"]["completion_tokens"]["known_sum"] == 1402
    assert record["total_latency_s"] is None and len(sources) >= 6


def test_session_sensitivity_preserves_primary_five_trials_and_excludes_only_named_pair():
    records = []
    for trial in range(5):
        for arm in ("baseline", "modified"):
            for index in range(4):
                row = synthetic_record(arm, index, 10 if arm == "baseline" else 5)
                row.update(sequence_id=f"unit-sequence-{trial}", trial=trial,
                           wall_s=1.0 if arm == "baseline" else (0.1 if trial == 2 else 0.5),
                           rush_attempt_id="old-session" if arm == "baseline" and trial == 2 else "new-session")
                records.append(row)
    interruptions = [{"model": "unit-test-model", "plugin": "pc-recheck-planner", "sequence_id": "unit-sequence-2"}]
    result = A.session_sensitivity(records, interruptions)[0]
    assert len(records) == 40
    assert result["primary"]["arms"]["baseline"]["sequences"] == 5
    assert result["sensitivity"]["arms"]["baseline"]["sequences"] == 4
    assert result["primary"]["paired_percent_reduction"]["wall_s"]["mean"] == 58
    assert result["sensitivity"]["paired_percent_reduction"]["wall_s"]["mean"] == 50
    assert result["excluded_trial_sessions"]["unit-sequence-2"] == {"baseline": ["old-session"], "modified": ["new-session"]}


def test_current_plugin_tree_matches_recorded_protocol_and_proves_validator_sources():
    protocol = A.read(ROOT / "final/evidence/comparison/model_1-v2/protocol.json")
    sources = A.audit_static_sources(ROOT / "final/datasets", ROOT / "plugins", [protocol])
    assert any("/verifier/" in row["path"] for row in sources)
    assert any(row["path"].endswith("datasets/manifest.json") for row in sources)


def test_analysis_rejects_public_input_drift_and_validator_mutation(tmp_path):
    # Minimal isolated fixture; never modifies a real plugin or experiment record.
    dataset, plugins = tmp_path / "data", tmp_path / "plugins"
    dataset.mkdir()
    files = {}
    for name in ("evaluation.jsonl", "controls.jsonl", "plan.json"):
        path = dataset / name
        path.write_text("{}\n")
        proof = A.file_record(path)
        files[name] = {k: proof[k] for k in ("sha256", "bytes")}
    (dataset / "manifest.json").write_text(json.dumps({"files": files}))
    hashes = {}
    for plugin in A.PLUGIN_LABELS:
        directory = plugins / plugin / "verifier"
        directory.mkdir(parents=True)
        (directory / "verify.py").write_text("# original independent verifier fixture\n")
        hashes[plugin] = A.current_plugin_source(directory.parent)[0]
    protocol = {"sources": hashes}
    A.audit_static_sources(dataset, plugins, [protocol])
    evaluation = dataset / "evaluation.jsonl"
    evaluation.write_text('{"changed":true}\n')
    with pytest.raises(ValueError, match="public dataset bytes"):
        A.audit_static_sources(dataset, plugins, [protocol])
    evaluation.write_text("{}\n")
    verifier = plugins / "pc-coverage-timeline/verifier/verify.py"
    verifier.write_text("# changed verifier must not approve historical evidence\n")
    with pytest.raises(ValueError, match="current plugin/verifier source"):
        A.audit_static_sources(dataset, plugins, [protocol])


def test_accounting_prefers_final_snapshot_and_never_adds_phase_amounts(tmp_path):
    midpoint = {"schema": "policycheck.accounting-snapshot/v1", "checked_at": "2026-12-11T18:23:43.516Z",
                "direct": {"usage": 0.05178405, "limit": 0.5, "remaining": 0.44821595},
                "rush": {"available": False, "http_status": 502}}
    (tmp_path / "accounting-midpoint.json").write_text(json.dumps(midpoint))
    observation, sources = A.audit_accounting(tmp_path)
    assert observation["observation_stage"] == "midpoint" and observation["direct"]["usage"] == 0.05178405
    assert observation["rush"].get("usage") is None and len(sources) == 1
    final = copy.deepcopy(midpoint)
    final.update(checked_at="2026-12-11T19:00:00Z")
    final["direct"].update(usage=0.06, remaining=0.44)
    (tmp_path / "accounting-final.json").write_text(json.dumps(final))
    observation, sources = A.audit_accounting(tmp_path)
    assert observation["observation_stage"] == "final" and observation["direct"]["usage"] == 0.06
    assert sources[0]["path"].endswith("accounting-final.json")
