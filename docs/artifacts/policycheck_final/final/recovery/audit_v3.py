"""Offline independent audit of the complete v3 comparison; no provider access.

Run only after the complete experiment and final budget snapshot are saved.
The optional original public archive supplies additional externally published
hash evidence; routine reproduction uses the distributed diagnosis hashes.
Physical history caches are unnecessary: their exact canonical bytes and every
recorded snapshot are reconstructed from retained successful task outputs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

SOURCE_NAMES = ("baseline.py", "comparison.py", "history.py", "openrouter_gateway.py")
USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "reasoning_tokens")
OLD_PUBLIC_SHA256 = "7ba3620931659c795a3b8f62cb96ae81af6c2603c111a5d5cbaf0e214a2667f5"
POLICY_ID = "monotonic-budget-bounded-key-reread/v1"
IGNORED_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def decode(text):
    def reject(_):
        raise ValueError("non-finite JSON value")
    return json.loads(text, object_pairs_hook=unique_pairs, parse_constant=reject)


def read(path):
    return decode(path.read_text(encoding="utf-8"))


def lines(path):
    return [decode(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def file_info(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"audit source is not a regular file: {path.name}")
    data = path.read_bytes()
    return {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}


def tree_info(root):
    hasher, files = hashlib.sha256(), {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in relative.parts) or path.name == ".DS_Store":
            continue
        if path.is_symlink():
            raise ValueError("plugin source symlink")
        if path.is_file():
            name, data = relative.as_posix().encode(), path.read_bytes()
            hasher.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
            files[relative.as_posix()] = file_info(path)
    return {"sha256": hasher.hexdigest(), "files": files}


def expected_positions(plan, model_slot):
    result = {}
    for kind, sequences in (("matched", plan["paired_sequences"]), ("zero_repeat", plan["zero_repeat_controls"])):
        for sequence in sequences:
            if sequence["model_slot"] != model_slot:
                continue
            for arm in ("baseline", "modified"):
                for index, (case_id, role) in enumerate(zip(sequence["case_ids"], sequence["roles"], strict=True)):
                    key = (sequence["sequence_id"], arm, index)
                    if key in result:
                        raise ValueError("duplicate planned position")
                    result[key] = (case_id, kind, role, sequence.get("trial", 0))
    return result


def usage_totals(calls):
    result = {}
    for field in USAGE_FIELDS:
        values = [(call.get("usage") or {}).get(field) for call in calls]
        known = [value for value in values if type(value) is int and value >= 0]
        missing = len(values) - len(known)
        result[field] = {"value": None if missing else sum(known), "known_sum": sum(known), "missing_calls": missing}
    return result


def history_identity(record, arguments, protocol):
    return {"format": "policycheck-verified-history-v1", "plugin_id": record["plugin"],
            "task_id": record["task"], "arguments": arguments, "source_digest": record["plugin_source_sha256"],
            "model": record["model"], "settings": {**record["settings"],
                "execution_environment": record["execution_environment"], "prompt_profile": protocol["prompt_profile"]},
            "harness_version": protocol["version"] + ":" + protocol["original_harness"]["selected_source_sha256"]}


def check_prompt(prompt, starts, original, profile, check, context):
    expected = {"system": original[0] + profile["suffix"], "user": original[1]}
    check(prompt == expected, "prompt_equals_original_plus_shared_suffix", context)
    check(prompt["system"].count(profile["suffix"]) == 1, "prompt_suffix_once", context)
    for call in starts:
        messages = call["messages"]
        systems = [message["content"] for message in messages if message["role"] == "system"]
        check(systems == [expected["system"]], "transmitted_system_suffix_once", context)
        users = [message["content"] for message in messages if message["role"] == "user"]
        check(bool(users) and users[0] == expected["user"], "transmitted_original_input", context)
        check(call["request_sha256"] == digest({"messages": messages, "tools": call["tools"]}),
              "transmitted_request_hash", context)


def failure_facts(record, calls, events):
    """Describe recorded transport/tool behavior without retaining model prose."""
    tool_events = [event["data"] for event in events if event["event"] == "task.tool"]
    accepted = [event for event in tool_events if event["name"] == "submit"
                and event.get("isError") is False and event.get("output") == "Submitted."]
    rejected = [event for event in tool_events if event.get("isError") is True]
    missing_fields = [event for event in rejected if "missing field(s):" in str(event.get("output"))]
    last = calls[-1] if calls else {}
    reply = last.get("response")
    empty = reply is not None and reply.get("content") in (None, "") and not reply.get("tool_calls")
    if record.get("admission_failure"):
        category = "local_budget_admission_interruption"
    elif accepted and last.get("error"):
        category = "accepted_submission_then_model_request_error"
    elif missing_fields:
        category = "required_fields_omitted_without_successful_completion"
    elif empty:
        category = "empty_normalized_final_reply_without_successful_completion"
    elif record["failure_stage"] == "missing_submission" and reply is not None and not reply.get("tool_calls"):
        category = "text_final_reply_without_submission"
    else:
        category = "other_recorded_failure"
    return {"category": category, "failure_stage": record["failure_stage"], "model_calls": len(calls),
            "accepted_submit_events": len(accepted), "rejected_tool_events": len(rejected),
            "required_field_rejection_events": len(missing_fields), "last_reply_normalized_empty": empty,
            "last_reply_text_characters": len((reply or {}).get("content") or ""),
            "last_reply_tool_calls": len((reply or {}).get("tool_calls", [])),
            "call_error_types": [call["error"]["type"] for call in calls if call.get("error")],
            "missing_fields_at_tools": dict(Counter(event["name"] for event in missing_fields))}


def check_budget_observations(observations, initial_highwater, check, context):
    highwater = Decimal(str(initial_highwater))
    previous = None
    decisions = Counter()
    for observation in observations:
        decisions[observation["decision"]] += 1
        index = observation["retry_index"]
        index_valid = type(index) is int and 0 <= index <= 3
        check(index_valid, "bounded_key_read_index", context)
        if not index_valid:
            continue
        check(observation["policy_id"] == POLICY_ID, "budget_policy_id", context)
        check(Decimal(observation["highwater_usage_usd"]) == highwater, "highwater_never_reset", context)
        if previous is not None and previous["decision"] == "rollback_retry":
            check(index == previous["retry_index"] + 1, "rollback_retry_contiguous", context)
        else:
            check(index == 0, "new_snapshot_read_starts_at_zero", context)
        check(observation["delay_before_s"] == (0, 1, 2, 4)[index], "bounded_key_read_delay", context)
        snapshot = observation["snapshot"]
        decision = observation["decision"]
        if decision != "reject_without_retry":
            usage = Decimal(snapshot["usage_usd"])
            limit, remaining = Decimal(snapshot["limit_usd"]), Decimal(snapshot["remaining_usd"])
            check(0 < limit <= Decimal("0.5") and 0 <= usage <= limit and 0 <= remaining <= limit,
                  "snapshot_provider_cap", context)
            check(snapshot["limit_reset"] is None, "snapshot_nonresetting_cap", context)
            expected = "monotonic_snapshot" if usage >= highwater else "rollback_stop" if index == 3 else "rollback_retry"
            check(decision == expected, "budget_snapshot_decision", context)
            if decision == "monotonic_snapshot":
                highwater = max(highwater, usage)
        previous = observation
    check(previous is None or previous["decision"] != "rollback_retry", "snapshot_retry_not_left_partial", context)
    return {"observations": len(observations), "decisions": dict(decisions), "final_highwater_usd": str(highwater)}


class Audit:
    def __init__(self, root):
        self.root = root.resolve()
        self.errors, self.artifacts = [], {}

    def check(self, condition, name, context=""):
        if not condition:
            self.errors.append({"check": name, "context": str(context)})

    def prove(self, path):
        relative = path.absolute().relative_to(self.root).as_posix()
        info = file_info(path)
        if relative in self.artifacts and self.artifacts[relative] != info:
            raise ValueError("audit source changed during verification")
        self.artifacts[relative] = info
        return info

    def json(self, path):
        self.prove(path)
        return read(path)

    def jsonl(self, path):
        self.prove(path)
        return lines(path)

    def old_probe(self, archive):
        diagnosis = self.json(self.root / "final/evidence/recovery/submission-diagnosis.json")
        original_protocol = diagnosis["original_protocol"]
        self.check(self.prove(self.root / original_protocol["path"]) ==
                   {key: original_protocol[key] for key in ("bytes", "sha256")}, "old_probe_protocol_unchanged")
        proofs = {source["path"]: {k: source[k] for k in ("bytes", "sha256")}
                  for position in diagnosis["positions"] for source in position["sources"]}
        for name, expected in proofs.items():
            self.check(self.prove(self.root / name) == expected, "old_probe_diagnosis_hash", name)
        old = self.root / diagnosis["original_collection"]
        positions = sorted(old.glob("*/*/request-*/comparison.json"))
        records = [self.json(path) for path in positions]
        self.check(len(records) == 32, "old_probe_exactly_32")
        self.check(all(record["success"] is False for record in records), "old_probe_failures_preserved")
        self.check(sum(record["model_calls"] for record in records) == 90, "old_probe_calls_preserved")
        result = {"positions": len(records), "successes": sum(r["success"] for r in records),
                  "actual_model_calls": sum(r["model_calls"] for r in records),
                  "failure_stages": dict(Counter(r["failure_stage"] for r in records)),
                  "distributed_diagnosis_hash_proofs": proofs, "external_public_snapshot": None}
        if archive is not None:
            info = file_info(archive)
            self.check(info["sha256"] == OLD_PUBLIC_SHA256, "original_published_archive_hash")
            with zipfile.ZipFile(archive) as source:
                manifest = decode(source.read("policycheck-final/BUNDLE-MANIFEST.json").decode())
                selected = [entry for entry in manifest["files"]
                            if entry["path"].startswith("final/evidence/comparison/model_2-v2/")]
                for entry in selected:
                    name = entry["path"]
                    expected = {key: entry[key] for key in ("sha256", "bytes")}
                    data = source.read("policycheck-final/" + name)
                    self.check({"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)} == expected,
                               "old_archive_member_integrity", name)
                    self.check(self.prove(self.root / name) == expected, "old_probe_published_hash", name)
            result["external_public_snapshot"] = {**info, "member_count": len(selected), "members": selected,
                "reproduction": "Optional original public Code_Evidence.zip, supplied separately; not nested in the new bundle."}
        return result

    def budgets(self, protocol, destination, admissions):
        old_path = self.root / "final/evidence/comparison/model_2-v2/cost-ledger.json"
        prior = self.json(old_path)
        result = []
        for folder in (self.root / "final/evidence/recovery/model_2-v3-pilot", destination):
            path = folder / "cost-ledger.json"
            ledger = self.json(path)
            context = path.relative_to(self.root).as_posix()
            self.check(ledger["inherited_from"]["ledger_sha256"] == self.prove(old_path)["sha256"],
                       "prior_ledger_bytes_inherited", context)
            for field in ("initial_usage_usd", "model", "execution_environment", "run_budget_usd",
                          "key_fingerprint", "model_metadata_sha256"):
                self.check(ledger[field] == prior[field], "ledger_identity_and_initial_preserved:" + field, context)
            self.check(ledger["checks"][:len(prior["checks"])] == prior["checks"], "prior_checks_preserved", context)
            self.check(ledger["budget_policy_id"] == POLICY_ID, "ledger_policy", context)
            self.check(ledger["model_metadata_sha256"] == digest(protocol["gateway_metadata"]["model_metadata"]),
                       "live_model_metadata_identity", context)
            inherited_high = max(Decimal(prior["initial_usage_usd"]), Decimal(prior["latest_snapshot"]["usage_usd"]),
                                 Decimal(prior.get("highwater_usage_usd", "0")),
                                 *(Decimal(check["usage_usd"]) for check in prior["checks"]))
            observed = check_budget_observations(self.jsonl(folder / "budget-observations.jsonl"),
                                                inherited_high, self.check, context)
            self.check(Decimal(observed["final_highwater_usd"]) == Decimal(ledger["highwater_usage_usd"]),
                       "final_observation_highwater_matches_ledger", context)
            current = ledger["checks"][len(prior["checks"]):]
            for entry in current:
                usage, limit = Decimal(entry["usage_usd"]), Decimal(entry["limit_usd"])
                spent = usage - Decimal(ledger["initial_usage_usd"])
                remaining = min(Decimal(entry["remaining_usd"]), Decimal(ledger["run_budget_usd"]) - spent, limit - usage)
                self.check(entry["allowed"] == (Decimal(entry["reserve_estimate_usd"]) <= remaining and remaining > 0),
                           "reservation_admission_decision", context)
                self.check(entry["limit_reset"] is None and 0 < limit <= Decimal("0.5"), "admission_hard_cap", context)
                self.check(Decimal(entry["run_spent_observed_usd"]) == spent, "inherited_cumulative_spend", context)
            self.check("finished_at" in ledger, "final_budget_snapshot_present", context)
            self.check(Decimal(ledger["final_observed_spend_usd"]) ==
                       Decimal(ledger["latest_snapshot"]["usage_usd"]) - Decimal(ledger["initial_usage_usd"]),
                       "final_cumulative_spend", context)
            if folder == destination:
                paid_checks = [entry for entry in current if entry["allowed"]]
                self.check(Counter(digest(entry) for entry in paid_checks) == Counter(digest(entry) for entry in admissions),
                           "each_actual_dispatch_has_exactly_one_admission", context)
            result.append({"ledger": context, "inherited_checks": len(prior["checks"]), "new_checks": len(current),
                "initial_usage_usd": ledger["initial_usage_usd"], "final_usage_usd": ledger["latest_snapshot"]["usage_usd"],
                "inherited_cumulative_spend_usd": ledger["final_observed_spend_usd"], **observed})
            prior, old_path = ledger, path
        return result


def run_audit(root, destination, archive=None):
    audit = Audit(root)
    check, prove, rd, jl = audit.check, audit.prove, audit.json, audit.jsonl
    protocol = rd(destination / "protocol.json")
    freeze = rd(root / "final/evidence/recovery/source-freeze-v3.json")
    profile = protocol["prompt_profile"]
    check(profile == freeze["prompt_profile"], "frozen_prompt_profile")
    check(hashlib.sha256(profile["suffix"].encode()).hexdigest() == profile["sha256"], "profile_suffix_digest")
    check(protocol["model_slot"] == "model_2" and protocol["execution_environment"] == "independent_openrouter_api",
          "explicit_independent_model_2")
    check(protocol["gateway_metadata"]["budget_policy"]["id"] == POLICY_ID, "frozen_budget_policy")
    fields = {"baseline.py": "baseline_sha256", "comparison.py": "controller_sha256",
              "history.py": "history_sha256", "openrouter_gateway.py": "independent_gateway_sha256"}
    for name in SOURCE_NAMES:
        actual = prove(root / freeze["source_root"] / name)["sha256"]
        check(actual == freeze["source"][name] == protocol[fields[name]], "frozen_execution_source", name)
    old_freeze = rd(root / "final/evidence/source-freeze-v2.json")
    for name in SOURCE_NAMES:
        check(prove(root / "final/experiment" / name)["sha256"] == old_freeze["source"][name], "old_frozen_source", name)
    check(freeze["source"]["history.py"] == old_freeze["source"]["history.py"], "history_library_byte_identical")
    dataset = root / "final/datasets"
    for name, expected in freeze["dataset_files"].items():
        check(prove(dataset / name) == expected == protocol["dataset_files"][name], "frozen_dataset", name)
    check(prove(dataset / "manifest.json")["sha256"] == freeze["dataset_manifest_sha256"] ==
          protocol["dataset_manifest_sha256"], "dataset_manifest_hash")
    check(prove(root / freeze["settings_file"])["sha256"] == freeze["settings_file_sha256"], "frozen_settings_file")
    check(rd(root / freeze["settings_file"])["settings"] == protocol["settings"], "settings_match_protocol")
    for name, field in (("model_2-v3-pilot/protocol.json", "pilot_protocol_sha256"),
                        ("compatibility-mcp-check.json", "compatibility_check_sha256"),
                        ("runtime-preflight.json", "runtime_preflight_sha256")):
        check(prove(root / "final/evidence/recovery" / name)["sha256"] == freeze[field], "frozen_preflight", name)
    plan = rd(dataset / "plan.json")
    check(digest(plan) == protocol["plan_sha256"], "plan_identity")
    expected = expected_positions(plan, "model_2")
    check(len(expected) == 210, "planned_210_positions")
    cases = {row["case_id"]: row for name in ("evaluation.jsonl", "controls.jsonl") for row in jl(dataset / name)}
    plugins = {name: tree_info(root / "plugins" / name) for name in protocol["sources"]}
    for name, info in plugins.items():
        check(info["sha256"] == protocol["sources"][name], "frozen_plugin_tree", name)
        for relative in info["files"]:
            prove(root / "plugins" / name / relative)

    # These original deterministic validators start only isolated local helpers.
    # No Model, gateway, credential reader, HTTP library or oracle is instantiated.
    import nanoagent
    from nanoagent.plugin import load_manifest
    from nanoagent.plugin.tasks import task_prompt
    from nanoagent.plugin.verifier import verify_input, verify_task
    from slimconfig import build_output

    runtime_root = Path(nanoagent.__file__).resolve().parent
    runtime_hashes = {name: file_info(runtime_root / name)["sha256"]
                      for name in protocol["original_harness"]["selected_source_hashes"]}
    check(runtime_hashes == protocol["original_harness"]["selected_source_hashes"], "fresh_verifier_original_runtime_source")
    manifests = {name: load_manifest(root / "plugins" / name) for name in plugins}
    paths = sorted(destination.glob("*/*/request-*/comparison.json"))
    request_directories = {path for path in destination.glob("*/*/request-*") if path.is_dir()}
    check(request_directories == {path.parent for path in paths}, "no_unfinished_request_directories")
    seen, episodes, admissions, records = {}, defaultdict(list), [], []
    counters, failures, call_distribution = Counter(), Counter(), Counter()
    failure_positions = []
    with tempfile.TemporaryDirectory(prefix="policycheck-v3-audit-verifiers-") as temp:
        for path in paths:
            record = rd(path)
            records.append(record)
            context = path.parent.relative_to(root).as_posix()
            key = (record["sequence_id"], record["arm"], record["request_index"])
            check(path.parent == destination / record["sequence_id"] / record["arm"] /
                  f"request-{record['request_index']:02d}", "record_matches_directory_position", context)
            check(key not in seen, "unique_position", context)
            seen[key] = record
            check(expected.get(key) == (record["case_id"], record["sequence_kind"], record["request_role"], record["trial"]),
                  "position_matches_plan", context)
            case = cases[record["case_id"]]
            arguments = rd(path.parent / "input.json")
            check(arguments == case["arguments"] and digest(arguments) == record["input_sha256"] == case["input_sha256"],
                  "frozen_input", context)
            for field in ("plugin", "task", "family"):
                check(record[field] == case[field], "case_identity:" + field, context)
            for field in ("model", "execution_environment", "settings", "original_harness", "prompt_profile"):
                check(record[field] == protocol[field], "result_protocol_identity:" + field, context)
            check(record["rush_attempt_id"] is None, "direct_run_not_rush_attempt", context)
            check(record["settings_sha256"] == digest(protocol["settings"]), "settings_hash", context)
            check(record["plugin_source_sha256"] == plugins[record["plugin"]]["sha256"], "record_plugin_source", context)
            check(type(record["success"]) is bool and type(record["model_calls"]) is int, "record_types", context)
            calls = rd(path.parent / "model-calls.json")
            check(len(calls) == record["model_calls"], "actual_calls_count", context)
            check([call["index"] for call in calls] == list(range(1, len(calls) + 1)), "actual_calls_indices", context)
            check(record["usage"] == usage_totals(calls), "usage_aggregation_including_missing", context)
            check(math.isclose(record["model_time_s"], sum(call["duration_s"] for call in calls), abs_tol=1e-9),
                  "model_duration_sum", context)
            check(math.isfinite(record["wall_s"]) and record["wall_s"] >= record["model_time_s"] >= 0,
                  "wall_contains_dispatch_time", context)
            counters["positions"] += 1
            counters["model_calls"] += len(calls)
            counters["successes"] += record["success"]
            counters[record["sequence_kind"] + "_positions"] += 1
            call_distribution[(record["arm"], record["history_hit"], len(calls), record["success"])] += 1
            if not record["success"]:
                failures[record["failure_stage"]] += 1
            manifest = manifests[record["plugin"]]
            task = manifest.task(record["task"])
            build_output(arguments, task.input_type)
            input_verdict = verify_input(manifest, task.tools[0], arguments).to_dict()
            check(input_verdict["valid"] is True and input_verdict["score"] == 1, "fresh_input_verifier", context)
            counters["fresh_input_verifiers"] += 1
            if record["output"] is not None:
                build_output(record["output"], task.output_type)
                verdict = verify_task(manifest, record["task"], arguments, record["output"], None, Path(temp)).to_dict()
                check(verdict == record["verdict"], "fresh_official_output_verdict_agrees", context)
                if record["success"]:
                    check(verdict["valid"] is True and verdict["score"] == 1, "success_has_valid_verdict", context)
                counters["fresh_output_verifiers"] += 1
                counters["fresh_valid_outputs"] += verdict["valid"] is True and verdict["score"] == 1
            else:
                check(not record["success"], "success_requires_output", context)
                counters["positions_without_submitted_output"] += 1
            raw_result = rd(path.parent / "result.json")
            for field in ("success", "model_calls", "output", "verdict", "usage", "input_sha256", "prompt_profile"):
                check(record[field] == raw_result[field], "comparison_preserves_runner_result:" + field, context)
            if record["history_hit"]:
                counters["history_hits"] += 1
                check(record["arm"] == "modified" and record["success"] and calls == [], "hit_zero_dispatch", context)
                check(rd(path.parent / "hit-verification.json") == record["verdict"], "hit_fresh_verification_record", context)
                check(0 < record["history_verifier_s"] <= record["history_lookup_s"] <= record["wall_s"],
                      "hit_verification_latency", context)
                check(not (path.parent / "events.jsonl").exists(), "hit_no_agent_execution_events", context)
            else:
                check(record["client_sha256"] == freeze["source"]["baseline.py"], "request_baseline_source", context)
                events = jl(path.parent / "events.jsonl")
                if not record["success"]:
                    failure_positions.append({"position": context, **failure_facts(record, calls, events)})
                starts = [event["data"] for event in events if event["event"] == "measurement.model.started"]
                finishes = [event["data"] for event in events if event["event"] == "measurement.model.finished"]
                check(len(starts) == len(calls) and finishes == calls, "actual_start_finish_trace", context)
                for start, call in zip(starts, calls, strict=True):
                    check(start["request_sha256"] == call["request_sha256"], "started_finished_request_hash", context)
                check_prompt(rd(path.parent / "prompt.json"), starts, task_prompt(manifest, task, arguments),
                             profile, check, context)
                pending = None
                for event in events:
                    if event["event"] == "measurement.admission.checked":
                        check(pending is None, "no_unused_admission_before_next", context)
                        pending = event["data"]["audit"]
                    elif event["event"] == "measurement.model.started":
                        check(pending is not None and pending["allowed"] is True, "dispatch_preceded_by_admission", context)
                        if pending is not None:
                            admissions.append(pending)
                        pending = None
                check(pending is None, "no_unused_admission_at_end", context)
                if record["success"]:
                    check(bool(calls), "uncached_success_has_real_calls", context)
                    check(any(event["event"] == "task.result" and event["data"]["response"] == record["output"]
                              for event in events), "actual_submitted_result", context)
                    check(any(event["event"] == "task.verdict" and event["data"] == record["verdict"]
                              for event in events), "actual_official_verdict_event", context)
                counters["actual_start_events"] += len(starts)
                counters["actual_finish_events"] += len(finishes)
            episodes[(record["sequence_id"], record["arm"])].append((record, arguments, context))
            if len(records) % 40 == 0:
                print(json.dumps({"offline_verified_positions": len(records), "audit_errors": len(audit.errors)}), flush=True)
    check(set(seen) == set(expected) and len(records) == 210, "complete_exact_210_positions")
    check(counters["matched_positions"] == 200 and counters["zero_repeat_positions"] == 10, "matched_control_denominators")
    for (_sequence, arm), group in episodes.items():
        computed, snapshot = {}, {}
        for record, arguments, context in sorted(group, key=lambda item: item[0]["request_index"]):
            identity = history_identity(record, arguments, protocol)
            key = digest(identity)
            if record["history_hit"]:
                check(key in computed and computed[key] == record["output"], "hit_has_prior_success_same_episode", context)
            elif arm == "modified" and record["success"]:
                check(record.get("history_stored") is True, "fresh_success_stored", context)
                computed[key] = record["output"]
                snapshot[key + ".json"] = digest({"identity": identity, "output": record["output"]})
            elif not record["success"]:
                check(record.get("history_stored") is not True, "failure_never_stored", context)
            check(record["history_snapshot_sha256"] == digest(snapshot), "reconstructed_history_snapshot", context)
            if record["sequence_kind"] == "zero_repeat":
                check(not record["history_hit"], "zero_repeat_control_is_cold", context)
            counters["history_snapshots_reconstructed"] += 1
    budget = audit.budgets(protocol, destination, admissions)
    old_probe = audit.old_probe(archive)
    prove(Path(__file__).absolute())
    # Detect source changes during the audit, including evidence copied mid-run.
    for name, expected_info in audit.artifacts.copy().items():
        check(file_info(root / name) == expected_info, "artifact_unchanged_through_audit", name)
    return {"schema": "policycheck.independent-audit/v3", "audited_at": datetime.now(timezone.utc).isoformat(),
            "success": not audit.errors, "errors": audit.errors, "protocol": destination.relative_to(root).as_posix(),
            "model": protocol["model"], "execution_environment": protocol["execution_environment"],
            "results": dict(counters), "failure_stages": dict(failures),
            "failure_categories": dict(Counter(position["category"] for position in failure_positions)),
            "failure_positions": failure_positions,
            "call_distribution": [{"arm": arm, "history_hit": hit, "calls": calls, "success": success, "positions": count}
                                  for (arm, hit, calls, success), count in sorted(call_distribution.items())],
            "budget_inheritance": budget, "old_probe_preservation": old_probe,
            "source_provenance": {"artifact_count": len(audit.artifacts), "manifest_sha256": digest(audit.artifacts),
                                  "artifacts": dict(sorted(audit.artifacts.items()))},
            "safety_and_scope": {"real_model_calls_made_by_audit": 0, "provider_api_requests_made_by_audit": 0,
                                 "credentials_read": False, "oracle_answers_read": False, "experimental_records_modified": False,
                                 "physical_history_cache_files_required": False},
            "limitations": ["This new protocol is a full rerun; the old 32 failures remain separate and unchanged.",
                "Audit success means evidence consistency, not 210 successful task executions. Genuine failures remain in denominators.",
                "Fresh verification uses the frozen official deterministic task verifier, not a newly implemented ground-truth oracle.",
                "Transmitted prompts are measured NanoAgent query arguments, not an independent provider wire capture.",
                "Provider response model identity is not separately captured; the explicit requested model and live metadata are bound.",
                "Budget usage is an observed cumulative key counter, subject to reporting delay; token estimates are not invoices.",
                "Physical cache bytes are reconstructed from prior successful outputs; this audit does not read local cache directories."]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--collection", default="final/evidence/comparison/model_2-v3")
    parser.add_argument("--output", default="final/evidence/recovery/independent-audit-v3.json")
    parser.add_argument("--old-public-archive", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    result = run_audit(root, root / args.collection, args.old_public_archive)
    destination = root / args.output
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"audit_success": result["success"], "results": result["results"],
                      "failure_stages": result["failure_stages"], "errors": result["errors"], "output": str(destination)}))
    return 0 if result["success"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
