"""Audit regression cases are synthetic and never require paid-run fixtures."""
from __future__ import annotations

import copy

import pytest

from final.recovery import audit_v3 as audit


def checker():
    errors = []
    def check(condition, name, context=""):
        if not condition:
            errors.append(name)
    return check, errors


def observation(usage, highwater="0.10", index=0, decision="monotonic_snapshot"):
    return {"policy_id": audit.POLICY_ID, "retry_index": index, "delay_before_s": (0, 1, 2, 4)[index],
            "highwater_usage_usd": highwater, "decision": decision,
            "snapshot": {"usage_usd": usage, "limit_usd": "0.50", "remaining_usd": "0.30", "limit_reset": None}}


def test_transient_rollback_retains_highwater_and_requires_monotonic_snapshot():
    check, errors = checker()
    result = audit.check_budget_observations([
        observation("0.09", decision="rollback_retry"),
        observation("0.08", index=1, decision="rollback_retry"),
        observation("0.12", index=2),
        observation("0.13", highwater="0.12"),
    ], "0.10", check, "synthetic")
    assert not errors
    assert result["final_highwater_usd"] == "0.13"
    assert result["decisions"] == {"rollback_retry": 2, "monotonic_snapshot": 2}


def test_persistent_rollback_is_a_retained_stop_not_successful_admission():
    check, errors = checker()
    result = audit.check_budget_observations([
        observation("0.09", index=i, decision="rollback_stop" if i == 3 else "rollback_retry") for i in range(4)
    ], "0.10", check, "synthetic")
    assert not errors
    assert result["final_highwater_usd"] == "0.10"
    assert result["decisions"]["rollback_stop"] == 1


@pytest.mark.parametrize(("field", "value", "error"), [
    ("highwater_usage_usd", "0", "highwater_never_reset"),
    ("decision", "monotonic_snapshot", "budget_snapshot_decision"),
    ("retry_index", 8, "bounded_key_read_index"),
    ("delay_before_s", 0.2, "bounded_key_read_delay"),
])
def test_forged_budget_recovery_is_rejected(field, value, error):
    check, errors = checker()
    item = observation("0.09", decision="rollback_retry")
    item[field] = value
    audit.check_budget_observations([item], "0.10", check, "synthetic")
    assert error in errors


def test_skipped_retry_and_excessive_provider_cap_are_detected():
    check, errors = checker()
    second = observation("0.12", index=2)
    second["snapshot"]["limit_usd"] = "1.00"
    audit.check_budget_observations([observation("0.09", decision="rollback_retry"), second], "0.10", check, "test")
    assert "rollback_retry_contiguous" in errors
    assert "snapshot_provider_cap" in errors


def test_prompt_proof_rejects_double_suffix_and_changed_actual_request():
    profile = {"suffix": " fixed suffix"}
    prompt = {"system": "original fixed suffix", "user": "original input"}
    messages = [{"role": "system", "content": prompt["system"]}, {"role": "user", "content": prompt["user"]}]
    starts = [{"messages": messages, "tools": [], "request_sha256": audit.digest({"messages": messages, "tools": []})}]
    check, errors = checker()
    audit.check_prompt(prompt, starts, ("original", "original input"), profile, check, "test")
    assert not errors
    modified = copy.deepcopy(starts)
    modified[0]["messages"][0]["content"] += profile["suffix"]
    audit.check_prompt(prompt, modified, ("original", "original input"), profile, check, "test")
    assert "transmitted_system_suffix_once" in errors
    assert "transmitted_request_hash" in errors


def test_history_identity_binds_profile_and_complete_input():
    record = {"plugin": "p", "task": "t", "plugin_source_sha256": "source", "model": "m",
              "settings": {"temperature": 0}, "execution_environment": "independent"}
    protocol = {"prompt_profile": {"id": "v3"}, "version": "v3", "original_harness": {"selected_source_sha256": "runtime"}}
    original = audit.history_identity(record, {"value": 1}, protocol)
    changed = audit.history_identity(record, {"value": 2}, protocol)
    assert audit.digest(original) != audit.digest(changed)
    other = audit.history_identity(record, {"value": 1}, {**protocol, "prompt_profile": {"id": "v4"}})
    assert audit.digest(original) != audit.digest(other)


def test_missing_usage_is_not_manufactured_as_zero():
    value = audit.usage_totals([{"usage": {"prompt_tokens": 7}}, {"usage": None}])
    assert value["prompt_tokens"] == {"value": None, "known_sum": 7, "missing_calls": 1}
    assert value["cached_tokens"] == {"value": None, "known_sum": 0, "missing_calls": 2}
    assert audit.usage_totals([])["total_tokens"] == {"value": 0, "known_sum": 0, "missing_calls": 0}


def test_failure_taxonomy_keeps_empty_normalized_reply_distinct_from_schema_rejection():
    record = {"failure_stage": "missing_submission"}
    calls = [{"response": {"content": None, "tool_calls": []}, "error": None}]
    empty = audit.failure_facts(record, calls, [])
    assert empty["category"] == "empty_normalized_final_reply_without_successful_completion"
    event = {"event": "task.tool", "data": {"name": "submit", "isError": True,
             "output": "Error: ValueError: Example is missing field(s): nullable_property"}}
    rejection = audit.failure_facts(record, calls, [event])
    assert rejection["category"] == "required_fields_omitted_without_successful_completion"
    assert rejection["accepted_submit_events"] == 0
    assert rejection["missing_fields_at_tools"] == {"submit": 1}


def test_failure_taxonomy_never_reclassifies_postsubmit_failure_as_success():
    record = {"failure_stage": "model_request"}
    event = {"event": "task.tool", "data": {"name": "submit", "isError": False, "output": "Submitted."}}
    facts = audit.failure_facts(record, [{"error": {"type": "APIError"}}], [event])
    assert facts["category"] == "accepted_submission_then_model_request_error"
    assert facts["call_error_types"] == ["APIError"]
    assert "success" not in facts


def test_plan_keeps_failures_in_denominator_and_duplicate_positions_reject():
    sequence = {"model_slot": "model_2", "sequence_id": "s", "case_ids": ["a", "a"],
                "roles": ["cold", "repeat"], "trial": 0}
    plan = {"paired_sequences": [sequence], "zero_repeat_controls": []}
    assert len(audit.expected_positions(plan, "model_2")) == 4
    plan["paired_sequences"].append(sequence)
    with pytest.raises(ValueError, match="duplicate planned"):
        audit.expected_positions(plan, "model_2")


def test_source_proofs_detect_changed_file(tmp_path):
    source = tmp_path / "source.json"
    source.write_text('{"public": 1}')
    instance = audit.Audit(tmp_path)
    instance.json(source)
    source.write_text('{"public": 2}')
    with pytest.raises(ValueError, match="source changed"):
        instance.prove(source)


def test_json_duplicate_keys_and_nonfinite_values_reject():
    with pytest.raises(ValueError, match="duplicate JSON"):
        audit.decode('{"success": false, "success": true}')
    with pytest.raises(ValueError, match="non-finite"):
        audit.decode('{"wall_s": NaN}')
