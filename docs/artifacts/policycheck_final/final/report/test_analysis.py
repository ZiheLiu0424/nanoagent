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


@pytest.mark.parametrize("values,mean_text,range_text", [
    ([0, 0, 0, None, None], "0 (n=3/5)", "0 to 0 (n=3/5)"),
    ([0, 0, 0, 0, None], "0 (n=4/5)", "0 to 0 (n=4/5)"),
    ([None] * 5, "N/A (n=0/5)", "N/A (n=0/5)"),
    ([10, 20, None, None, None], "15 (n=2/5)", "10 to 20 (n=2/5)"),
    ([0] * 5, "0", "0 to 0"),
])
def test_appendix_token_means_and_ranges_show_known_counts(values, mean_text, range_text):
    summary = A.stats(values)
    before = copy.deepcopy(summary)
    assert B.known_mean(summary, 0) == mean_text
    assert B.known_range(summary, 0) == range_text
    assert summary == before  # Formatting never fills missing values or changes statistics.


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


def test_same_model_new_primary_and_old_probe_have_distinct_collection_identities(tmp_path):
    registry = []
    identities = []
    for name, version, role in (("new", "v3", "primary"), ("old", "v2", "incomplete_probe")):
        folder = tmp_path / name
        folder.mkdir()
        protocol = {"model": "same-unit-model", "version": version}
        (folder / "protocol.json").write_text(json.dumps(protocol))
        identity = A.collection_identity(folder)
        identities.append(identity)
        A.register_collection(identity, protocol, registry, role)
    assert len(registry) == 2 and identities[0]["collection_id"] != identities[1]["collection_id"]
    with pytest.raises(ValueError, match="duplicate collection"):
        A.register_collection(identities[1], protocol, registry, "incomplete_probe")
    # Renaming a copy does not make another independent experiment.
    renamed = {**identities[1], "collection_id": "unit-renamed-copy"}
    with pytest.raises(ValueError, match="duplicate collection"):
        A.register_collection(renamed, protocol, registry, "incomplete_probe")


def test_distinct_same_model_primary_collections_are_not_silently_pooled():
    records = [synthetic_record("baseline", 0, 10), synthetic_record("modified", 0, 5)]
    records[0]["collection_id"], records[1]["collection_id"] = "old", "new"
    with pytest.raises(ValueError, match="distinct collection identities"):
        A.aggregate(records)


def test_compatibility_profile_must_match_protocol_and_both_arms(tmp_path):
    import hashlib

    suffix = "\n\nUnit-only shared completion instruction."
    profile = {"id": "unit-compat", "suffix": suffix, "sha256": hashlib.sha256(suffix.encode()).hexdigest()}
    assert A.check_prompt_profile({"prompt_profile": profile}, {"prompt_profile": profile}) == profile
    with pytest.raises(ValueError, match="prompt_profile differs"):
        A.check_prompt_profile({}, {"prompt_profile": profile})
    corrupt = {**profile, "sha256": "not-the-suffix-hash"}
    with pytest.raises(ValueError, match="suffix fingerprint"):
        A.check_prompt_profile({"prompt_profile": corrupt}, {"prompt_profile": corrupt})
    records = [synthetic_record("baseline", 0, 10), synthetic_record("modified", 0, 5)]
    records[0]["prompt_profile"] = profile
    with pytest.raises(ValueError, match="different prompt profiles"):
        A.aggregate(records)
    prompt = {"system": "Original unit system" + suffix, "user": "Unit input"}
    (tmp_path / "prompt.json").write_text(json.dumps(prompt))
    messages = [{"role": key, "content": value} for key, value in prompt.items()]
    event = {"event": "measurement.model.started", "data": {"messages": messages, "tools": [],
             "request_sha256": A.digest({"messages": messages, "tools": []})}}
    audited = A.audit_prompt_trace(tmp_path, profile, [event], ("Original unit system", "Unit input"), 1)
    assert audited["status"] == "verified" and audited["actual_dispatches_checked"] == 1
    event["data"]["messages"][0]["content"] = "Arm-specific substituted system"
    with pytest.raises(ValueError, match="actually dispatched"):
        A.audit_prompt_trace(tmp_path, profile, [event], ("Original unit system", "Unit input"), 1)


def test_failure_related_token_reduction_is_flagged_without_deleting_any_trial():
    records = [synthetic_record("baseline", i, 10, i != 2) for i in range(4)]
    records += [synthetic_record("modified", i, 1, False) for i in range(4)]
    episodes, groups, _ = A.aggregate(records)
    assert len(episodes) == 2 and sum(e["requests"] for e in episodes) == 8
    assert groups[0]["paired_percent_reduction"]["total_tokens"]["mean"] == 90
    assert groups[0]["fully_successful_pairs"] == 0 and groups[0]["pairs_with_failed_requests"] == 1


def test_reproduction_commands_retain_both_full_collections_and_old_probe():
    analysis = {"protocols": [{"collection_path": "final/evidence/comparison/model_1-v2"},
                              {"collection_path": "final/evidence/comparison/model_2-v3"}],
                "supplementary_exploration": [{"collection_path": "final/evidence/supplementary/model_2-v2"}],
                "incomplete_probes": [{"collection_path": "final/evidence/comparison/model_2-v2"}]}
    make, analyzer = B.reproduction_commands(analysis)
    assert "  SECONDARY_RUN=final/evidence/comparison/model_2-v3" in make
    assert sum("--comparison-root " in line for line in analyzer) == 2
    assert "  --incomplete-probe-root final/evidence/comparison/model_2-v2" in analyzer


def test_cross_session_task_text_only_applies_to_matching_rush_model():
    group = {"model": "rush-model", "plugin": "pc-coverage-timeline",
             "execution_environment": "rush_harness_official_gateway"}
    analysis = {"session_sensitivity": [{"model": "rush-model", "plugin": "pc-coverage-timeline",
                "excluded_sequence_ids": ["model_1.pc-coverage-timeline.t2"],
                "sensitivity": {"arms": {"baseline": {"sequences": 4}}}}]}
    _, timing = B.task_interpretations(group, analysis)
    assert "cross-session" in timing and "t2" in timing and "n=4" in timing
    gemini = {**group, "model": "gemini-unit", "execution_environment": "independent_openrouter_api"}
    _, timing = B.task_interpretations(gemini, analysis)
    assert "cross-session" not in timing and "n=4" not in timing
    assert "cross-session" not in B.task_interpretations(group, {"session_sensitivity": []})[1]


def test_control_success_counts_are_separate_from_matched_trials():
    controls = [{"plugin": plugin, "arms": {arm: {"requests": 1, "successes": int(plugin != "pc-payment-ledger")}
                 for arm in ("baseline", "modified")}} for plugin in A.PLUGIN_LABELS]
    note = B.control_success_note(controls)
    assert "8/10 successfully completed and verified requests" in note
    assert "Payment ledger 0/2" in note and "outside the 200 requests" in note
    for group in controls:
        for arm in group["arms"].values():
            arm["successes"] = 1
    note = B.control_success_note(controls)
    assert "10/10" in note and "tasks with failures" not in note


def test_accounting_text_does_not_imply_rush_was_queried_again():
    accounting = A.read(ROOT / "final/evidence/recovery/accounting-v3-final.json")
    note = B.rush_accounting_note(accounting["rush"])
    assert "RUSH was not queried again during this revision" in note
    assert "last retained observation" in note and "HTTP 502" in note
    assert accounting["rush"]["last_observation_at"] in note
    assert "The RUSH accounting query returned" not in note


@pytest.mark.parametrize("compatibility", [False, True])
def test_plot_legends_survive_missing_first_task_tokens(tmp_path, monkeypatch, compatibility):
    # Unit-only figure data, never experimental evidence or a final-report artifact.
    from matplotlib.figure import Figure

    groups = []
    for index, plugin in enumerate(list(A.PLUGIN_LABELS)[:2]):
        metrics = {"total_tokens": A.stats([None] if index == 0 else [10, 12]), "wall_s": A.stats([1, 2])}
        groups.append({"model": "unit-model", "kind": "matched", "plugin": plugin,
                       "arms": {arm: {"metrics": metrics} for arm in ("baseline", "modified")}})
    figures = []
    def inspect_figure(figure, path, **kwargs):
        figures.append({"legend": [t.get_text() for t in figure.axes[0].get_legend().get_texts()],
                        "na": [t.get_text() for t in figure.axes[0].texts],
                        "actual_bars": len(figure.axes[0].patches),
                        "token_top": figure.axes[0].get_ylim()[1], "data_top": figure.axes[0].dataLim.ymax})
    monkeypatch.setattr(Figure, "savefig", inspect_figure)
    A.plots({"models": ["unit-model"], "groups": groups,
             "protocols": [{"model": "unit-model", "prompt_profile": {"id": "unit"} if compatibility else None}]}, tmp_path)
    assert len(figures) == 2  # Both PNG and standalone PDF retain the same complete legend.
    for figure in figures:
        baseline_label = "Baseline (shared compat. prompt)" if compatibility else "Original NanoAgent"
        assert figure["legend"] == [baseline_label, "Verified-result reuse"]
        assert figure["na"] == ["N/A", "N/A"] and figure["actual_bars"] == 2
        assert bool(figure["token_top"] >= figure["data_top"] * 1.25) is compatibility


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


def retained_output_verifier(workspace):
    from nanoagent.plugin import load_manifest
    from nanoagent.plugin.verifier import verify_task
    from slimconfig import build_output

    manifests = {p: load_manifest(ROOT / "plugins" / p) for p in A.PLUGIN_LABELS}
    def verify(case, output):
        manifest = manifests[case["plugin"]]
        build_output(output, manifest.task(case["task"]).output_type)
        verdict = verify_task(manifest, case["task"], case["arguments"], output, None, workspace)
        return verdict.valid and verdict.score == 1
    return verify


def test_posthoc_accepted_submissions_do_not_become_completed_requests(tmp_path):
    dataset = ROOT / "final/datasets"
    cases = {r["case_id"]: r for name in ("evaluation.jsonl", "controls.jsonl")
             for r in [json.loads(line) for line in (dataset / name).read_text().splitlines() if line]}
    verifier = retained_output_verifier(tmp_path)
    probe, _ = A.audit_incomplete_probe(ROOT / "final/evidence/comparison/model_2-v2", dataset, cases, verifier)
    before = copy.deepcopy(probe)
    diagnostic, proof = A.audit_submission_diagnosis(ROOT / "final/evidence/recovery/submission-diagnosis.json",
                                                    probe, cases, verifier)
    assert diagnostic["posthoc_valid_accepted_submissions"] == 19
    assert diagnostic["classification_counts"] == {
        "accepted_submission_then_post_submission_provider_error": 19,
        "required_nullable_fields_omitted_then_no_corrected_submit": 8,
        "empty_normalized_reply_before_any_submit": 4,
        "local_budget_admission_interruption": 1,
    }
    assert diagnostic["original_completed_verified_requests"] == 0
    assert diagnostic["promoted_to_primary_results"] == 0 and probe == before
    assert all("model_2-diagnostic" not in source["path"] for source in proof)
    corrupted = copy.deepcopy(probe)
    corrupted["requests"][0]["success"] = True
    with pytest.raises(ValueError, match="relabels an original result"):
        A.audit_submission_diagnosis(ROOT / "final/evidence/recovery/submission-diagnosis.json", corrupted, cases, verifier)


def test_actual_compatibility_pilot_profiles_and_sources_checked_offline(tmp_path):
    folder = ROOT / "final/evidence/comparison/model_2-v3"
    protocol = {**A.read(folder / "protocol.json"), **A.collection_identity(folder)}
    support, sources = A.audit_compatibility_support([protocol], retained_output_verifier(tmp_path), False)
    assert support["pilot_successes"] == 5 and support["pilot_model_calls"] == 15
    assert support["include_pilot_in_primary_comparison"] is False and support["pre_improvement_task0"] is False
    source_paths = {s["path"] for s in sources}
    assert "final/evidence/recovery/source-freeze-v3.json" in source_paths
    assert "final/evidence/recovery/model_2-v3-pilot/batch.json" in source_paths
    assert "final/evidence/recovery/submission-diagnosis.json" in source_paths
    assert "final/evidence/recovery/model_2-v3-pilot/budget-observations.jsonl" in source_paths
    assert sum(p.endswith("/model-calls.json") for p in source_paths) == 5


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
    recovery = tmp_path / "recovery"
    recovery.mkdir()
    later = copy.deepcopy(final)
    later.update(checked_at="2026-12-11T23:00:00Z")
    later["direct"].update(usage=0.12, remaining=0.38)
    (recovery / "accounting-v3-final.json").write_text(json.dumps(later))
    observation, sources = A.audit_accounting(tmp_path, compatibility=True)
    assert observation["direct"]["usage"] == 0.12 and observation["direct"]["remaining"] == 0.38
    assert sources[0]["path"].endswith("recovery/accounting-v3-final.json")
    original, _ = A.audit_accounting(tmp_path)
    assert original["direct"]["usage"] == 0.06  # The earlier collection still uses its original as-of boundary.


def test_final_compatibility_analysis_requires_independent_audit_and_accounting(tmp_path, monkeypatch):
    folder = tmp_path / "final/evidence/recovery"
    (folder / "model_2-v3-pilot").mkdir(parents=True)
    for name in ("source-freeze-v3.json", "submission-diagnosis.json", "model_2-v3-pilot/protocol.json",
                 "model_2-v3-pilot/batch.json"):
        (folder / name).write_text("{}")
    monkeypatch.setattr(A, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="independent-audit-v3.json.*accounting-v3-final.json"):
        A.audit_compatibility_support([{"prompt_profile": {"id": "unit"}}], lambda c, o: True, True)
