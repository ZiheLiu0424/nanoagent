"""Audit actual final-run records, aggregate paired trials and draw the main plot.

No model calls, oracle answers, or simulated measurements enter this analysis.
Incomplete collections are rejected unless --allow-partial is explicitly selected.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_LABELS = {
    "pc-coverage-timeline": "Coverage", "pc-claim-allocation": "Allocation",
    "pc-payment-ledger": "Ledger", "pc-evidence-audit": "Evidence", "pc-recheck-planner": "Recheck",
}
FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "reasoning_tokens")
IGNORED_SOURCE_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}


def read(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    def invalid(value):
        raise ValueError(f"non-finite JSON constant: {value}")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def file_record(path):
    try:
        name = path.resolve().relative_to(ROOT)
    except ValueError:
        name = path.resolve()
    return {"path": str(name), "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "bytes": path.stat().st_size}


def collection_identity(folder):
    """A collection is a retained protocol at a location, not just a model name."""
    proof = file_record(folder / "protocol.json")
    return {"collection_id": digest({"protocol_path": proof["path"], "protocol_sha256": proof["sha256"]}),
            "collection_path": str(Path(proof["path"]).parent), "protocol_sha256": proof["sha256"]}


def register_collection(identity, protocol, registry, role):
    # The same protocol copied to another location is still duplicate evidence.
    if any(old["collection_id"] == identity["collection_id"] or old["protocol_sha256"] == identity["protocol_sha256"]
           for old in registry):
        raise ValueError("duplicate collection/protocol evidence cannot be counted twice")
    if role == "primary" and any(old["role"] == role and old["model"] == protocol["model"] for old in registry):
        raise ValueError("multiple primary collections for one model require explicit reconciliation, not silent pooling")
    registry.append({**identity, "model": protocol["model"], "role": role,
                     "prompt_profile": protocol.get("prompt_profile")})


def check_prompt_profile(record, protocol):
    profile = protocol.get("prompt_profile")
    if record.get("prompt_profile") != profile:
        raise ValueError("request prompt_profile differs from its shared baseline/modified protocol")
    if profile is not None:
        if (not isinstance(profile, dict) or not isinstance(profile.get("id"), str)
                or not isinstance(profile.get("suffix"), str) or not profile["suffix"]
                or hashlib.sha256(profile["suffix"].encode()).hexdigest() != profile.get("sha256")):
            raise ValueError("prompt_profile lacks a valid exact suffix fingerprint")
    return profile


def audit_prompt_trace(directory, profile, events, original_prompt, model_calls):
    """Check the actual prompt dispatched on every uncached compatibility request."""
    started = [e["data"] for e in events if e["event"] == "measurement.model.started"]
    if len(started) != model_calls:
        raise ValueError("compatibility prompt audit lacks the actual model-start events")
    prompt_path = directory / "prompt.json"
    if not prompt_path.exists() and not started:
        return {"profile_id": profile["id"], "actual_dispatches_checked": 0, "status": "failed_before_prompt"}
    system, user = original_prompt
    expected = {"system": system + profile["suffix"], "user": user}
    if read(prompt_path) != expected:
        raise ValueError("saved compatibility prompt differs from original task plus shared suffix")
    for event in started:
        messages = event["messages"]
        if (not messages or messages[0] != {"role": "system", "content": expected["system"]}
                or next((m for m in messages if m.get("role") == "user"), None)
                != {"role": "user", "content": expected["user"]}):
            raise ValueError("actually dispatched compatibility prompt differs from shared protocol")
        if event["request_sha256"] != digest({"messages": messages, "tools": event["tools"]}):
            raise ValueError("actual compatibility request fingerprint mismatch")
    return {"profile_id": profile["id"], "actual_dispatches_checked": len(started),
            "system_sha256": hashlib.sha256(expected["system"].encode()).hexdigest(),
            "user_sha256": hashlib.sha256(user.encode()).hexdigest(), "status": "verified"}


def original_task_prompt(case):
    from nanoagent.plugin import load_manifest
    from nanoagent.plugin.tasks import task_prompt

    manifest = load_manifest(ROOT / "plugins" / case["plugin"])
    return task_prompt(manifest, manifest.task(case["task"]), case["arguments"])


def current_plugin_source(root):
    """Match baseline.tree_digest byte framing and return proof for every hashed file."""
    hasher = hashlib.sha256()
    sources = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in IGNORED_SOURCE_DIRS for part in relative.parts) or path.name == ".DS_Store":
            continue
        if path.is_symlink():
            raise ValueError("analysis plugin source contains a symlink")
        if path.is_file():
            name, data = relative.as_posix().encode(), path.read_bytes()
            hasher.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
            sources.append(file_record(path))
    return hasher.hexdigest(), sources


def audit_static_sources(dataset_root, plugin_root, protocols):
    """Reject drift before importing a plugin or using a public dataset argument."""
    manifest_path = dataset_root / "manifest.json"
    manifest = read(manifest_path)
    sources = [file_record(manifest_path)]
    for name in ("evaluation.jsonl", "controls.jsonl", "plan.json"):
        path = dataset_root / name
        proof = file_record(path)
        if {k: proof[k] for k in ("sha256", "bytes")} != manifest["files"].get(name):
            raise ValueError("public dataset bytes differ from frozen manifest: " + name)
        sources.append(proof)
    for plugin in PLUGIN_LABELS:
        source_hash, proof = current_plugin_source(plugin_root / plugin)
        if not proof or any(protocol["sources"].get(plugin) != source_hash for protocol in protocols):
            raise ValueError("current plugin/verifier source differs from frozen protocol: " + plugin)
        sources.extend(proof)
    return sources


def audit_accounting(folder, compatibility=False):
    """Prefer the final as-of observation; never infer an invoice from phase deltas."""
    names = (("recovery/accounting-v3-final.json",) if compatibility else ()) + ("accounting-final.json", "accounting-midpoint.json")
    path = next((folder / name for name in names
                 if (folder / name).exists()), None)
    if path is None:
        return None, []
    snapshot = read(path)
    if snapshot.get("schema") != "policycheck.accounting-snapshot/v1" or not isinstance(snapshot.get("checked_at"), str):
        raise ValueError("accounting snapshot lacks a recognized schema or observation time")
    for provider in ("direct", "rush"):
        observation = snapshot.get(provider, {})
        if not isinstance(observation, dict):
            raise ValueError("accounting provider observation must be an object")
        for field in ("usage", "limit", "remaining"):
            value = observation.get(field)
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value)):
                raise ValueError("accounting amount must be finite or unknown")
    return {**snapshot, "source": file_record(path)["path"],
            "observation_stage": "final" if "final" in path.stem else "midpoint"}, [file_record(path)]


def stats(values):
    known = [v for v in values if v is not None]
    if any(type(v) not in (int, float) or not math.isfinite(v) for v in known):
        raise ValueError("statistics require finite measured numbers")
    return {"n": len(known), "missing": len(values) - len(known),
            "mean": statistics.mean(known) if known else None,
            "sample_sd": statistics.stdev(known) if len(known) > 1 else None,
            "min": min(known) if known else None, "max": max(known) if known else None}


def known_total(values):
    return sum(values) if all(v is not None for v in values) else None


def usage_from_calls(calls):
    result = {}
    for field in FIELDS:
        values = [(c.get("usage") or {}).get(field) for c in calls]
        known = [v for v in values if type(v) is int and v >= 0]
        missing = len(values) - len(known)
        result[field] = {"value": sum(known) if not missing else None,
                         "known_sum": sum(known), "missing_calls": missing}
    return result


def audit_task0(folder):
    rows, sources = [], []
    for path in sorted(folder.glob("0.1.0/*/verification.json")):
        verification = read(path)
        d = path.parent
        raw = read(d / "session.json")
        session = raw.get("session", raw)
        turn = session["chat"][-1]
        tools = [t for t in turn["tools"] if t["name"] == verification["task"]]
        if len(tools) != 1 or len(turn["tools"]) != 1:
            raise ValueError(f"Task 0 must contain exactly the selected main task: {d.name}")
        actual = json.loads(tools[0]["output"])
        inputs = read(d / "input.json")
        if tools[0]["arguments"] != inputs["arguments"] or actual["output"] != verification["output"]:
            raise ValueError("Task 0 input/output evidence mismatch")
        events = [json.loads(line) for line in (d / "events.jsonl").read_text().splitlines() if line]
        completed = [e for e in events if e.get("event") == "agent" and e.get("data", {}).get("type") == "run.completed"]
        if len(completed) != 1:
            raise ValueError("Task 0 lacks exactly one completion record")
        metrics = completed[0]["data"]["metrics"]
        calls = [c for step in metrics["steps"] for c in step.get("model_calls", [])]
        normalized = usage_from_calls(calls)
        for field in FIELDS:
            if normalized[field]["value"] != metrics["usage"].get(field):
                raise ValueError(f"Task 0 usage mismatch: {field}")
        success = actual["verdict"].get("valid") is True and not turn.get("error") and session.get("running") is None
        if success != verification["passed"]:
            raise ValueError("Task 0 success mismatch")
        rows.append({"plugin": verification["plugin"], "task": verification["task"],
                     "model": verification["model"], "phase": "final_task0_unmodified_app",
                     "execution_environment": "rush_app",
                     "input_tokens": normalized["prompt_tokens"]["value"],
                     "output_tokens": normalized["completion_tokens"]["value"],
                     "cached_tokens": normalized["cached_tokens"]["value"],
                     "total_tokens": normalized["total_tokens"]["value"],
                     "latency_s": metrics["duration_s"], "success": success,
                     "failure_stage": "" if success else "task_or_verifier",
                     "failure_reason": "" if success else str(turn.get("error") or actual["verdict"].get("message")),
                     "model_calls": len(calls), "session_id": verification["sessionId"],
                     "finished_at": completed[0]["receivedAt"],
                     "latency_scope": "app runner including nested task; excludes browser and pre-run network"})
        sources.extend(file_record(d / name) for name in ("verification.json", "session.json", "events.jsonl", "input.json"))
    if {r["plugin"] for r in rows} != set(PLUGIN_LABELS):
        raise ValueError("Task 0 must retain an actual app record for each of the five tasks")
    return rows, sources


def verify_request(path, protocol, cases, verifier):
    record = read(path)
    directory = path.parent
    case = cases[record["case_id"]]
    profile = check_prompt_profile(record, protocol)
    arguments = read(directory / "input.json")
    if arguments != case["arguments"] or digest(arguments) != record["input_sha256"]:
        raise ValueError(f"actual input differs from frozen dataset: {path}")
    if record["plugin"] != case["plugin"] or record["task"] != case["task"]:
        raise ValueError("request task identity mismatch")
    if record["model"] != protocol["model"] or record["settings"] != protocol["settings"]:
        raise ValueError("model/settings differ within a protocol")
    if record.get("execution_environment") != protocol.get("execution_environment"):
        raise ValueError("execution environment differs within a protocol")
    if digest(record["settings"]) != record["settings_sha256"]:
        raise ValueError("settings fingerprint mismatch")
    if record["plugin_source_sha256"] != protocol["sources"][record["plugin"]]:
        raise ValueError("plugin source differs within a protocol")
    if record["original_harness"] != protocol["original_harness"]:
        raise ValueError("underlying NanoAgent differs within a protocol")
    calls = read(directory / "model-calls.json")
    if len(calls) != record["model_calls"] or usage_from_calls(calls) != record["usage"]:
        raise ValueError("reported usage or model-call count disagrees with actual call records")
    if type(record["success"]) is not bool or type(record["history_hit"]) is not bool:
        raise ValueError("success and hit flags must be booleans")
    if type(record["wall_s"]) not in (int, float) or record["wall_s"] < 0 or not math.isfinite(record["wall_s"]):
        raise ValueError("request lacks a finite measured wall time")
    prompt_audit = None
    if record["history_hit"]:
        if record["arm"] != "modified" or calls or not record["success"]:
            raise ValueError("a verified history hit must succeed in modified arm with zero actual calls")
        if read(directory / "hit-verification.json") != record["verdict"]:
            raise ValueError("cache hit does not match its actual verification record")
    else:
        event_rows = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines() if line]
        if profile is not None:
            prompt_audit = audit_prompt_trace(directory, profile, event_rows, original_task_prompt(case), len(calls))
        submitted = [r["data"]["response"] for r in event_rows if r["event"] == "task.result"]
        verdicts = [r["data"] for r in event_rows if r["event"] == "task.verdict"]
        if record["output"] is not None and (not submitted or submitted[-1] != record["output"]):
            raise ValueError("result output was not actually submitted in the task trace")
        if record["verdict"] is not None and (not verdicts or verdicts[-1] != record["verdict"]):
            raise ValueError("result verdict differs from the original task trace")
        if record["success"] and not calls:
            raise ValueError("successful cold baseline/miss requires an actual model invocation")
    verified = None
    if record["output"] is not None:
        verified = verifier(case, record["output"])
    if record["success"] and (verified is not True or record["verdict"].get("valid") is not True):
        raise ValueError("reported success failed the fresh deterministic verifier")
    if not record["success"] and not record.get("failure_stage"):
        raise ValueError("failed execution lacks an explicit failure stage")
    sources = [file_record(path), file_record(directory / "input.json"), file_record(directory / "model-calls.json")]
    extras = ["hit-verification.json"] if record["history_hit"] else ["events.jsonl", "prompt.json"]
    sources += [file_record(directory / name) for name in extras if (directory / name).exists()]
    return {**record, "fresh_verifier_valid": verified, "prompt_audit": prompt_audit,
            "evidence_path": file_record(path)["path"],
            "evidence_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}, sources


def audit_supplementary(folder, verifier):
    """Later direct-model baseline exploration; never relabeled pre-improvement app exploration."""
    rows, sources = [], [file_record(folder / "protocol.json")]
    for path in sorted(folder.rglob("result.json")):
        r = read(path)
        if "arm" in r or r.get("history_hit"):
            raise ValueError("supplementary exploration must use the unmodified baseline runner")
        if r["plugin"] not in PLUGIN_LABELS or r["model"] in {"test/model", "unit-model"}:
            raise ValueError("unsupported supplementary task/model")
        d = path.parent
        arguments = read(d / "input.json")
        calls = read(d / "model-calls.json")
        if digest(arguments) != r["input_sha256"] or len(calls) != r["model_calls"] or usage_from_calls(calls) != r["usage"]:
            raise ValueError("supplementary actual input/call/usage evidence mismatch")
        events = [json.loads(line) for line in (d / "events.jsonl").read_text().splitlines() if line]
        outputs = [e["data"]["response"] for e in events if e["event"] == "task.result"]
        verdicts = [e["data"] for e in events if e["event"] == "task.verdict"]
        if r["output"] is not None and (not outputs or outputs[-1] != r["output"]):
            raise ValueError("supplementary output was not submitted in the actual trace")
        if r["verdict"] is not None and (not verdicts or verdicts[-1] != r["verdict"]):
            raise ValueError("supplementary verdict does not match the actual trace")
        if r["success"] and (not calls or r["verdict"].get("valid") is not True
                             or not verifier({"plugin": r["plugin"], "task": r["task"], "arguments": arguments}, r["output"])):
            raise ValueError("supplementary success could not be independently verified")
        rows.append({"plugin": r["plugin"], "task": r["task"], "model": r["model"],
                     "collection_path": file_record(folder / "protocol.json")["path"].removesuffix("/protocol.json"),
                     "execution_environment": r.get("execution_environment", "not_recorded"),
                     "phase": "post_implementation_supplementary_baseline_exploration",
                     "trial": r["trial"], "input_tokens": r["usage"]["prompt_tokens"]["value"],
                     "output_tokens": r["usage"]["completion_tokens"]["value"],
                     "cached_tokens": r["usage"]["cached_tokens"]["value"],
                     "latency_s": r["wall_s"], "success": r["success"],
                     "failure_stage": r.get("failure_stage"), "failure_reason": r.get("failure"),
                     "model_calls": len(calls), "finished_at": r["finished_at"],
                     "source": file_record(path)["path"]})
        sources.extend(file_record(d / name) for name in ("result.json", "input.json", "model-calls.json", "events.jsonl"))
        if (d / "prompt.json").exists():
            sources.append(file_record(d / "prompt.json"))
    if not rows:
        raise ValueError("supplementary collection contains no actual results")
    return rows, sources


def audit_submission_diagnosis(path, probe, cases, verifier):
    """Recheck accepted tool submissions without promoting failed task executions."""
    diagnosis = read(path)
    if (diagnosis.get("schema") != "policycheck.submission-diagnosis/v1" or diagnosis.get("diagnostic_only") is not True
            or diagnosis["original_collection"] != probe["collection_path"]
            or diagnosis["original_protocol"]["sha256"] != probe["protocol_sha256"]):
        raise ValueError("posthoc diagnosis belongs to a different collection/protocol")
    records = {str(Path(r["evidence_path"]).parent.relative_to(probe["collection_path"])): r for r in probe["requests"]}
    if len(diagnosis["positions"]) != len(records) or {r["position"] for r in diagnosis["positions"]} != set(records):
        raise ValueError("posthoc diagnosis does not cover exactly the original observed requests")
    counts, sources, accepted_valid = Counter(), [file_record(path)], 0
    for item in diagnosis["positions"]:
        original = records[item["position"]]
        if any(item[a] != original[b] for a, b in (("original_success", "success"),
                ("original_failure_stage", "failure_stage"), ("original_model_calls", "model_calls"))):
            raise ValueError("posthoc diagnosis relabels an original result")
        for proof in item["sources"]:
            source = file_record(ROOT / proof["path"])
            if source != proof:
                raise ValueError("posthoc diagnosis source bytes changed")
            sources.append(source)
        directory = ROOT / Path(original["evidence_path"]).parent
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines() if line]
        submitted = [e["data"] for e in events if e["event"] == "task.tool" and e["data"].get("name") == "submit"]
        accepted = [e for e in submitted if e.get("isError") is False and e.get("output") == "Submitted."]
        if item["accepted_submit_events"] != len(accepted) or item["rejected_submit_events"] != sum(e.get("isError") is True for e in submitted):
            raise ValueError("posthoc diagnosis submit counts disagree with actual tool events")
        if accepted:
            output = accepted[-1]["arguments"]
            if (item["category"] != "accepted_submission_then_post_submission_provider_error"
                    or item["submit_output_sha256"] != digest(output) or item.get("posthoc_valid") is not True
                    or not verifier(cases[original["case_id"]], output)):
                raise ValueError("posthoc accepted submission failed fresh independent verification")
            # A valid tool call does not imply Agent.run returned or task.verdict was produced.
            if original["success"] or original["output"] is not None or original["verdict"] is not None:
                raise ValueError("posthoc-only accepted submission has been promoted into a completed request")
            accepted_valid += 1
        counts[item["category"]] += 1
    if dict(counts) != diagnosis["classification_counts"] or accepted_valid != diagnosis["posthoc_check"]["fresh_official_verifier_valid"]:
        raise ValueError("posthoc diagnostic aggregate disagrees with retained positions")
    return {"source": file_record(path)["path"], "diagnostic_only": True,
            "original_collection_id": probe["collection_id"], "classification_counts": dict(counts),
            "posthoc_valid_accepted_submissions": accepted_valid,
            "original_completed_verified_requests": probe["successes"], "promoted_to_primary_results": 0,
            "interpretation": "Accepted submit arguments were independently checked after failure; original task completion, success, cache state, hits and formal denominators remain unchanged."}, sources


def audit_compatibility_support(protocols, verifier, require_complete):
    """Bind prospective compatibility comparisons to frozen code and real pilot evidence."""
    chosen = [p for p in protocols if p.get("prompt_profile") is not None]
    if not chosen:
        return None, []
    folder = ROOT / "final/evidence/recovery"
    required = [folder / name for name in ("source-freeze-v3.json", "submission-diagnosis.json",
                "model_2-v3-pilot/protocol.json", "model_2-v3-pilot/batch.json")]
    audit_path = folder / "independent-audit-v3.json"
    accounting_path = folder / "accounting-v3-final.json"
    if require_complete:
        required += [audit_path, accounting_path]
    missing = [str(path.relative_to(ROOT)) for path in required if not path.exists()]
    if missing:
        raise ValueError("compatibility comparison lacks required final supporting evidence: " + ", ".join(missing))
    freeze = read(folder / "source-freeze-v3.json")
    sources = [file_record(path) for path in required]
    field_map = {"baseline.py": "baseline_sha256", "comparison.py": "controller_sha256",
                 "history.py": "history_sha256", "openrouter_gateway.py": "independent_gateway_sha256"}
    for name, field in field_map.items():
        proof = file_record(ROOT / freeze["source_root"] / name)
        if proof["sha256"] != freeze["source"][name] or any(p[field] != proof["sha256"] for p in chosen):
            raise ValueError("compatibility frozen source does not match the actual protocol")
        sources.append(proof)
    pilot_root = folder / "model_2-v3-pilot"
    pilot_protocol = read(pilot_root / "protocol.json")
    if file_record(pilot_root / "protocol.json")["sha256"] != freeze["pilot_protocol_sha256"]:
        raise ValueError("compatibility pilot protocol differs from the prospective freeze")
    for protocol in chosen:
        if (protocol["prompt_profile"] != freeze["prompt_profile"]
                or pilot_protocol["prompt_profile"] != protocol["prompt_profile"]
                or pilot_protocol["model"] != protocol["model"]
                or pilot_protocol["settings"] != protocol["settings"]):
            raise ValueError("compatibility pilot/freeze/formal model, settings or prompt profile differ")
        if (protocol["dataset_manifest_sha256"] != freeze["dataset_manifest_sha256"]
                or protocol["dataset_files"] != freeze["dataset_files"]):
            raise ValueError("compatibility formal dataset differs from the prospective freeze")
    if require_complete:
        audit = read(audit_path)
        if (audit.get("schema") != "policycheck.independent-audit/v3" or audit.get("success") is not True
                or audit.get("protocol") not in {p["collection_path"] for p in chosen}
                or audit.get("results", {}).get("positions") != 210
                or audit["results"].get("matched_positions") != 200
                or audit["results"].get("zero_repeat_positions") != 10):
            raise ValueError("compatibility independent audit is not complete for the selected collection")
    pilot_rows, proof = audit_supplementary(pilot_root, verifier)
    sources.extend(proof)
    batch = read(pilot_root / "batch.json")
    actual_results = [read(ROOT / r["source"]) for r in pilot_rows]
    if sorted(batch["results"], key=lambda r: r["plugin"]) != sorted(actual_results, key=lambda r: r["plugin"]):
        raise ValueError("compatibility pilot batch differs from actual individual results")
    if len(pilot_rows) != 5 or {r["plugin"] for r in pilot_rows} != set(PLUGIN_LABELS):
        raise ValueError("compatibility pilot must preserve all five task observations")
    for record, result in zip(pilot_rows, actual_results, strict=True):
        profile = check_prompt_profile(result, pilot_protocol)
        if any(result[key] != pilot_protocol[key] for key in ("model", "settings", "execution_environment", "original_harness")):
            raise ValueError("compatibility pilot result identity differs from its protocol")
        directory = (ROOT / record["source"]).parent
        case = {"plugin": result["plugin"], "task": result["task"], "arguments": read(directory / "input.json")}
        planned = next(c for c in pilot_protocol["cases"] if c["plugin"] == case["plugin"] and c["task"] == case["task"])
        if (case["arguments"] != planned["arguments"]
                or result["plugin_source_sha256"] != chosen[0]["sources"][case["plugin"]]):
            raise ValueError("compatibility pilot input/source differs from retained protocol")
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines() if line]
        audit_prompt_trace(directory, profile, events, original_task_prompt(case), result["model_calls"])
    for name in ("runtime-preflight.json", "compatibility-mcp-check.json", "independent-audit-v3.json"):
        path = folder / name
        if path.exists():
            sources.append(file_record(path))
    for collection in (pilot_root, *(ROOT / p["collection_path"] for p in chosen)):
        for name in ("cost-ledger.json", "budget-observations.jsonl"):
            path = collection / name
            if path.exists():
                sources.append(file_record(path))
    return {"phase": "post_implementation_compatibility_recovery", "source_freeze": file_record(required[0])["path"],
            "prompt_profile": freeze["prompt_profile"], "pilot": pilot_rows,
            "pilot_successes": sum(r["success"] for r in pilot_rows),
            "pilot_model_calls": sum(r["model_calls"] for r in pilot_rows),
            "include_pilot_in_primary_comparison": False, "pre_improvement_task0": False,
            "independent_audit": file_record(audit_path)["path"] if audit_path.exists() else None}, sources


def audit_incomplete_probe(folder, dataset_root, cases, verifier):
    """Audit an interrupted collection without treating it as a completed efficacy experiment."""
    protocol = read(folder / "protocol.json")
    identity = collection_identity(folder)
    plan = read(dataset_root / "plan.json")
    if protocol["dataset_manifest_sha256"] != hashlib.sha256((dataset_root / "manifest.json").read_bytes()).hexdigest():
        raise ValueError("probe dataset manifest fingerprint mismatch")
    if protocol["plan_sha256"] != digest(plan):
        raise ValueError("probe plan fingerprint mismatch")
    expected = {}
    for kind, entries in (("matched", plan["paired_sequences"]), ("zero_repeat", plan["zero_repeat_controls"])):
        for sequence in entries:
            if sequence["model_slot"] != protocol["model_slot"]:
                continue
            for arm in ("baseline", "modified"):
                for index, case_id in enumerate(sequence["case_ids"]):
                    expected[(sequence["sequence_id"], arm, index)] = {
                        "case_id": case_id, "sequence_kind": kind, "request_role": sequence["roles"][index],
                        "trial": sequence.get("trial", 0), "family": cases[case_id]["family"]}
    rows, sources, actual, all_calls, rejections = [], [file_record(folder / "protocol.json")], set(), [], []
    event_counts = Counter()
    for path in sorted(folder.rglob("comparison.json")):
        record, proof = verify_request(path, protocol, cases, verifier)
        key = (record["sequence_id"], record["arm"], record["request_index"])
        if key not in expected or key in actual:
            raise ValueError("probe has a duplicate or unplanned position")
        if path != folder / key[0] / key[1] / f"request-{key[2]:02d}" / "comparison.json":
            raise ValueError("probe record directory does not match request identity")
        if any(record[k] != v for k, v in expected[key].items()):
            raise ValueError("probe request has relabeled case/role/trial/family")
        actual.add(key)
        rows.append({**record, **identity})
        sources.extend(proof)
        all_calls.extend(read(path.parent / "model-calls.json"))
        events = [json.loads(line) for line in (path.parent / "events.jsonl").read_text().splitlines() if line]
        event_counts.update(e["event"] for e in events)
        rejections.extend({"sequence_id": key[0], "arm": key[1], "request_index": key[2],
                           "time": e["time"], "error": e["data"]["error"]}
                          for e in events if e["event"] == "measurement.admission.rejected")
    if not rows or len(actual) == len(expected):
        raise ValueError("incomplete probe must contain real observed and unexecuted positions")
    if event_counts["measurement.model.started"] != len(all_calls) or event_counts["measurement.model.finished"] != len(all_calls):
        raise ValueError("probe model-call records differ from actual start/finish events")
    groups = []
    for plugin in PLUGIN_LABELS:
        planned = sum(cases[v["case_id"]]["plugin"] == plugin for v in expected.values())
        subset = [r for r in rows if r["plugin"] == plugin]
        groups.append({"plugin": plugin, "planned": planned, "observed": len(subset),
                       "unexecuted": planned - len(subset), "successes": sum(r["success"] for r in subset),
                       "history_hits": sum(r["history_hit"] for r in subset),
                       "model_calls": sum(r["model_calls"] for r in subset)})
    arms = []
    for arm in ("baseline", "modified"):
        subset = [r for r in rows if r["arm"] == arm]
        arms.append({"arm": arm, "observed": len(subset), "successes": sum(r["success"] for r in subset),
                     "history_hits": sum(r["history_hit"] for r in subset),
                     "model_calls": sum(r["model_calls"] for r in subset),
                     "failure_stages": dict(Counter(r["failure_stage"] for r in subset))})
    cost = None
    ledger_path = folder / "cost-ledger.json"
    if ledger_path.exists():
        ledger = read(ledger_path)
        if ledger["model"] != protocol["model"] or ledger["execution_environment"] != protocol["execution_environment"]:
            raise ValueError("probe cost ledger belongs to a different model/environment")
        cost = {"initial_usage_usd": ledger["initial_usage_usd"],
                "latest_snapshot": ledger["latest_snapshot"],
                "final_observed_spend_usd": ledger["final_observed_spend_usd"],
                "interpretation": "As-of cumulative key ledger observation, not a settled final invoice; delayed earlier observations must not be added to this cumulative amount or to its run delta."}
        sources.append(file_record(ledger_path))
    return {**identity, "phase": "incomplete_supplementary_reliability_compatibility_probe",
            "include_in_primary_comparison": False, "protocol": protocol,
            "model": protocol["model"], "execution_environment": protocol["execution_environment"],
            "planned": len(expected), "observed": len(rows), "unexecuted": len(expected) - len(rows),
            "successes": sum(r["success"] for r in rows), "history_hits": sum(r["history_hit"] for r in rows),
            "model_calls": len(all_calls), "calls_without_complete_token_usage": sum(
                any(type((c.get("usage") or {}).get(k)) is not int for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
                for c in all_calls),
            "failure_stages": dict(Counter(r["failure_stage"] for r in rows)),
            "failure_reasons": [dict(zip(("stage", "type", "message"), key, strict=True), count=count)
                                for key, count in sorted(Counter(
                                    (r["failure_stage"], (r.get("failure") or {}).get("type", ""),
                                     (r.get("failure") or {}).get("message", "")) for r in rows).items())],
            "event_counts": dict(event_counts), "admission_rejections": rejections,
            "tasks": groups, "arms": arms, "requests": rows, "cost_observation": cost,
            "missing_positions": [dict(zip(("sequence_id", "arm", "request_index"), key, strict=True))
                                  for key in sorted(set(expected) - actual)]}, sources


def audit_interruptions(folder):
    """Retain extra infrastructure attempts without inventing their unfinished usage."""
    rows, sources = [], []
    for path in sorted(folder.glob("*/interruption.json")):
        note = read(path)
        directory = path.parent / f"request-{note['request_index']:02d}"
        for name, expected_hash in note["files"].items():
            source = directory / name
            if hashlib.sha256(source.read_bytes()).hexdigest() != expected_hash:
                raise ValueError("interrupted-attempt archive changed")
            sources.append(file_record(source))
        state = read(directory / "state.json")
        arguments = read(directory / "input.json")
        if state["input_sha256"] != digest(arguments) or state["rush_attempt_id"] != note["attempt_id"]:
            raise ValueError("interruption identity or input mismatch")
        events = [json.loads(line) for line in (directory / "events.jsonl").read_text().splitlines() if line]
        started = [e for e in events if e["event"] == "measurement.model.started"]
        finished = [e for e in events if e["event"] == "measurement.model.finished"]
        start_indices = [e["data"]["index"] for e in started]
        finish_indices = [e["data"]["index"] for e in finished]
        if len(set(start_indices)) != len(start_indices) or len(set(finish_indices)) != len(finish_indices):
            raise ValueError("interruption has duplicate model-call indices")
        if not set(finish_indices) <= set(start_indices):
            raise ValueError("interruption finished a model call without a start event")
        if len(started) != note["started_model_call_records"] or len(finished) != note["finished_model_call_records"]:
            raise ValueError("interruption counts differ from retained trace")
        finished_by_index = {e["data"]["index"]: e["data"] for e in finished}
        calls = [finished_by_index.get(index, {"usage": None}) for index in start_indices]
        if any(e["event"] in {"task.result", "task.verdict"} for e in events):
            raise ValueError("an interruption archive unexpectedly contains a completed task output")
        rows.append({"sequence_id": note["sequence"], "arm": note["arm"], "request_index": note["request_index"],
                     "model": state["model"], "plugin": state["plugin"], "task": state["task"],
                     "trial": state["trial"], "rush_attempt_id": note["attempt_id"],
                     "started_model_calls": len(started), "finished_model_calls": len(finished),
                     "unfinished_model_calls": len(started) - len(finished), "usage": usage_from_calls(calls),
                     "known_finished_model_time_s": sum(e["data"]["duration_s"] for e in finished),
                     "total_latency_s": None, "first_model_start": started[0]["time"] if started else None,
                     "last_retained_event": events[-1]["time"] if events else None,
                     "reason": note["reason"], "cause_qualification": note["cause_qualification"],
                     "primary_request_policy": note["primary_request_policy"], "evidence_path": file_record(path)["path"]})
        sources.append(file_record(path))
    return rows, sources


def aggregate(records):
    for model in {r["model"] for r in records}:
        selected = [r for r in records if r["model"] == model]
        if len({r.get("collection_id") for r in selected}) > 1:
            raise ValueError("cannot pool distinct collection identities for the same model")
        if len({canonical(r.get("prompt_profile")) for r in selected}) > 1:
            raise ValueError("cannot compare baseline/modified arms with different prompt profiles")
    sequences = defaultdict(list)
    for r in records:
        sequences[(r["model"], r["plugin"], r["sequence_kind"], r["sequence_id"], r["arm"])].append(r)
    episodes = []
    for (model, plugin, kind, sequence, arm), values in sorted(sequences.items()):
        environments = {r.get("execution_environment", "not_recorded") for r in values}
        if len(environments) != 1:
            raise ValueError("cannot combine a sequence across execution environments")
        metrics = {field: known_total([r["usage"][field]["value"] for r in values]) for field in FIELDS}
        episodes.append({"model": model, "plugin": plugin, "kind": kind, "sequence_id": sequence,
                         "execution_environment": next(iter(environments)),
                         "arm": arm, "trial": values[0]["trial"], "family": values[0]["family"],
                         "requests": len(values), "successes": sum(r["success"] for r in values),
                         "history_hits": sum(r["history_hit"] for r in values),
                         "wall_s": sum(r["wall_s"] for r in values),
                         "model_calls": sum(r["model_calls"] for r in values), **metrics})
    groups = []
    keys = sorted({(e["model"], e["plugin"], e["kind"]) for e in episodes})
    for model, plugin, kind in keys:
        chosen = [e for e in episodes if (e["model"], e["plugin"], e["kind"]) == (model, plugin, kind)]
        environments = {e["execution_environment"] for e in chosen}
        if len(environments) != 1:
            raise ValueError("cannot compare or pool arms across execution environments")
        arms = {}
        for arm in ("baseline", "modified"):
            subset = [e for e in chosen if e["arm"] == arm]
            arms[arm] = {"sequences": len(subset), "requests": sum(e["requests"] for e in subset),
                         "successes": sum(e["successes"] for e in subset),
                         "history_hits": sum(e["history_hits"] for e in subset),
                         "metrics": {k: stats([e[k] for e in subset]) for k in (*FIELDS, "wall_s", "model_calls")}}
        pair_rows = []
        for seq_id in sorted({e["sequence_id"] for e in chosen}):
            pair = {e["arm"]: e for e in chosen if e["sequence_id"] == seq_id}
            if set(pair) != {"baseline", "modified"}:
                continue
            changes = {}
            for field in ("total_tokens", "wall_s", "model_calls"):
                a, b = pair["baseline"][field], pair["modified"][field]
                changes[field] = None if a is None or b is None or a == 0 else 100 * (a - b) / a
            pair_rows.append({"sequence_id": seq_id,
                              "both_arms_fully_successful": all(e["successes"] == e["requests"] for e in pair.values()),
                              **changes})
        groups.append({"model": model, "plugin": plugin, "kind": kind, "arms": arms,
                       "execution_environment": next(iter(environments)),
                       "collection_id": next((r.get("collection_id") for r in records if r["model"] == model), None),
                       "fully_successful_pairs": sum(p["both_arms_fully_successful"] for p in pair_rows),
                       "pairs_with_failed_requests": sum(not p["both_arms_fully_successful"] for p in pair_rows),
                       "paired_percent_reduction": {k: stats([p[k] for p in pair_rows])
                                                    for k in ("total_tokens", "wall_s", "model_calls")}})
    roles = []
    for key in sorted({(r["model"], r["plugin"], r["arm"], r["request_role"]) for r in records}):
        subset = [r for r in records if (r["model"], r["plugin"], r["arm"], r["request_role"]) == key]
        roles.append(dict(zip(("model", "plugin", "arm", "role"), key, strict=True)))
        roles[-1].update(n=len(subset), successes=sum(r["success"] for r in subset),
                         hits=sum(r["history_hit"] for r in subset), wall_s=stats([r["wall_s"] for r in subset]),
                         total_tokens=stats([r["usage"]["total_tokens"]["value"] for r in subset]))
    return episodes, groups, roles


def session_sensitivity(records, interruptions):
    """Preserve the primary trial set and separately remove interrupted cross-session pairs."""
    output = []
    affected = {(r["model"], r["plugin"]) for r in interruptions}
    for model, plugin in sorted(affected):
        selected = [r for r in records if (r["model"], r["plugin"], r["sequence_kind"]) == (model, plugin, "matched")]
        if not selected:
            continue
        excluded = sorted({r["sequence_id"] for r in interruptions if (r["model"], r["plugin"]) == (model, plugin)})
        retained = [r for r in selected if r["sequence_id"] not in excluded]
        if not retained:
            continue
        _, primary, _ = aggregate(selected)
        _, sensitivity, _ = aggregate(retained)
        sessions = {sequence: {arm: sorted({r["rush_attempt_id"] for r in selected
                                            if r["sequence_id"] == sequence and r["arm"] == arm
                                            and r.get("rush_attempt_id")})
                               for arm in ("baseline", "modified")} for sequence in excluded}
        output.append({"model": model, "plugin": plugin, "excluded_sequence_ids": excluded,
                       "excluded_trial_sessions": sessions, "primary": primary[0], "sensitivity": sensitivity[0],
                       "interpretation": "Supplementary sensitivity, not deletion from the primary results. Session/provider/network timing may confound latency; differences are not all attributable to reuse."})
    return output


def analyze(comparison_roots, task0_root, dataset_root, allow_partial=False, supplementary_roots=(),
            incomplete_probe_roots=(), interruption_root=None):
    import tempfile

    from nanoagent.plugin import load_manifest
    from nanoagent.plugin.verifier import verify_task
    from slimconfig import build_output

    selected_protocols = [read(folder / "protocol.json") for folder in (*comparison_roots, *incomplete_probe_roots)]
    static_sources = audit_static_sources(dataset_root, ROOT / "plugins", selected_protocols)
    for relative in ("final/evidence/platform-capabilities.json", "final/evidence/runtime-source-comparison.json",
                     "final/evidence/independent-audit.json",
                     "final/packaging/local-runtime-preflight.json", "final/evidence/terminal-setup/runtime-preflight.json",
                     "final/evidence/terminal-setup/direct-runtime-preflight.json",
                     "final/report/runtime-dependency-resolution.json"):
        if (ROOT / relative).exists():
            static_sources.append(file_record(ROOT / relative))
    for folder, pattern in ((ROOT / "final/evidence/terminal-setup", "*preflight.json"),
                            (ROOT / "final/evidence/terminal-setup", "session-*-rebuild.json"),
                            (ROOT / "final/evidence/terminal-setup", "*consecutive-mcp-check.json"),
                            (ROOT / "final/evidence/terminal-sessions", "session-*.json")):
        static_sources.extend(file_record(path) for path in sorted(folder.glob(pattern)))
    for relative in ("final/packaging/REBUILD_ENVIRONMENT.md", "final/packaging/rebuild-dependencies.txt"):
        if (ROOT / relative).exists():
            static_sources.append(file_record(ROOT / relative))
    plan = read(dataset_root / "plan.json")
    cases = {c["case_id"]: c for name in ("evaluation.jsonl", "controls.jsonl")
             for c in [json.loads(line) for line in (dataset_root / name).read_text().splitlines() if line]}
    manifests = {p: load_manifest(ROOT / "plugins" / p) for p in PLUGIN_LABELS}
    records, sources, protocols, missing, supplementary, probes = [], list(static_sources), [], [], [], []
    collections = []
    actual_models = set()
    with tempfile.TemporaryDirectory(prefix="policycheck-final-report-") as folder:
        workspace = Path(folder)
        def verifier(case, output):
            manifest = manifests[case["plugin"]]
            try:
                build_output(output, manifest.task(case["task"]).output_type)
            except (TypeError, ValueError):
                return False
            checked = verify_task(manifest, case["task"], case["arguments"], output, None, workspace)
            return checked.valid and checked.score == 1
        for collection in comparison_roots:
            protocol = read(collection / "protocol.json")
            identity = collection_identity(collection)
            register_collection(identity, protocol, collections, "primary")
            actual_models.add(protocol["model"])
            if protocol["dataset_manifest_sha256"] != hashlib.sha256((dataset_root / "manifest.json").read_bytes()).hexdigest():
                raise ValueError("experiment does not use this frozen dataset manifest")
            if protocol["plan_sha256"] != digest(plan):
                raise ValueError("experiment plan fingerprint mismatch")
            protocols.append({**protocol, **identity})
            sources.append(file_record(collection / "protocol.json"))
            expected = set()
            for kind, entries in (("matched", plan["paired_sequences"]), ("zero_repeat", plan["zero_repeat_controls"])):
                for sequence in entries:
                    if sequence["model_slot"] != protocol["model_slot"]:
                        continue
                    for arm in ("baseline", "modified"):
                        for index, case_id in enumerate(sequence["case_ids"]):
                            expected.add((sequence["sequence_id"], arm, index))
                            path = collection / sequence["sequence_id"] / arm / f"request-{index:02d}" / "comparison.json"
                            if not path.exists():
                                missing.append({**identity, "model": protocol["model"], "sequence": sequence["sequence_id"],
                                                "arm": arm, "request_index": index, "path": str(path)})
                                continue
                            record, proof = verify_request(path, protocol, cases, verifier)
                            if (record["sequence_id"], record["arm"], record["request_index"]) != (sequence["sequence_id"], arm, index):
                                raise ValueError("request path/identity mismatch")
                            if record["case_id"] != case_id or record["sequence_kind"] != kind:
                                raise ValueError("request does not match its planned sequence")
                            if record["request_role"] != sequence["roles"][index]:
                                raise ValueError("request role was relabeled")
                            if record["family"] != cases[case_id]["family"] or record["trial"] != sequence.get("trial", 0):
                                raise ValueError("request fixture family or trial was relabeled")
                            records.append({**record, **identity})
                            sources.extend(proof)
            actual = set()
            for path in collection.rglob("comparison.json"):
                record = read(path)
                key = (record["sequence_id"], record["arm"], record["request_index"])
                if key in actual or key not in expected:
                    raise ValueError(f"duplicate or unplanned comparison request: {path}")
                actual.add(key)
        for folder in supplementary_roots:
            extra_rows, extra_sources = audit_supplementary(folder, verifier)
            supplementary.extend(extra_rows)
            sources.extend(extra_sources)
        for folder in incomplete_probe_roots:
            probe, proof = audit_incomplete_probe(folder, dataset_root, cases, verifier)
            register_collection(collection_identity(folder), probe["protocol"], collections, "incomplete_probe")
            diagnosis_path = ROOT / "final/evidence/recovery/submission-diagnosis.json"
            if diagnosis_path.exists() and read(diagnosis_path)["original_collection"] == probe["collection_path"]:
                diagnosis, diagnostic_sources = audit_submission_diagnosis(diagnosis_path, probe, cases, verifier)
                probe["submission_diagnosis"] = diagnosis
                proof.extend(diagnostic_sources)
            probes.append(probe)
            sources.extend(proof)
        compatibility, support_sources = audit_compatibility_support(protocols, verifier, not allow_partial or not missing)
        sources.extend(support_sources)
    if missing and not allow_partial:
        raise ValueError(f"comparison is incomplete: {len(missing)} request positions are missing; no final analysis written")
    if not records:
        raise ValueError("no actual comparison records found")
    task0, task0_sources = audit_task0(task0_root)
    sources.extend(task0_sources)
    interruptions, interruption_sources = audit_interruptions(interruption_root or ROOT / "final/evidence/interruptions")
    sources.extend(interruption_sources)
    accounting, accounting_sources = audit_accounting(ROOT / "final/evidence", compatibility is not None)
    sources.extend(accounting_sources)
    episodes, groups, roles = aggregate(records)
    sensitivity = session_sensitivity(records, interruptions)
    failures = [{k: r.get(k) for k in ("model", "plugin", "sequence_id", "arm", "request_index", "request_role",
                                      "failure_stage", "failure", "wall_s", "evidence_path")} for r in records if not r["success"]]
    return {"schema": "policycheck.final-analysis/v1", "complete": not missing,
            "missing_requests": missing, "models": sorted(actual_models), "protocols": protocols, "collections": collections,
            "task0": task0, "supplementary_exploration": supplementary,
            "compatibility_recovery": compatibility,
            "incomplete_probes": probes,
            "infrastructure_interruptions": interruptions, "session_sensitivity": sensitivity,
            "accounting_observation": accounting,
            "environments": {p["model"]: p.get("execution_environment", "not_recorded") for p in protocols},
            "request_count": len(records), "success_count": sum(r["success"] for r in records),
            "failures": failures, "episodes": episodes, "groups": groups, "request_roles": roles,
            "requests": records, "sources": sources,
            "definitions": {"primary_unit": "Full A,A,A',A' sequence including warm-up and failures",
                            "latency": "sum of measured wall_s; includes lookup, validation, model/tool work and persistence; direct-provider runs also include the GET /key budget admission check before each actual model dispatch",
                            "admission_latency": "both arms use the same direct-provider admission guard; a verified history hit dispatches no model and skips its GET /key check; saved wall time therefore includes avoided admission overhead as well as avoided inference",
                            "model_time": "model_time_s sums timed actual model queries and excludes pre-dispatch admission checks; admission durations remain in measurement.admission.checked events",
                            "tokens": "provider input + output, not plus cached/reasoning subsets",
                            "missing_usage": "null remains unknown; known_sum is not substituted",
                            "variation": "sample SD across five paired trials; not a confidence interval",
                            "collection_identity": "retained protocol location plus SHA-256; older incomplete attempts stay separate even when their underlying model matches a completed collection",
                            "compatibility_prompt": "when declared, both arms use original task prompt plus the same exact compatibility suffix; it is not the original RUSH prompt protocol or a second pre-improvement Task 0 model",
                            "failure_confounding": "all completed positions, including failures, remain in totals; lower cost or time with failed requests does not by itself demonstrate efficiency at equal correctness",
                            "controls": "one fresh control per task/model/arm, outside five-trial matched estimates"}}


def write_csv(path, rows):
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def plots(analysis, destination):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11.5, "axes.spines.top": False,
                         "axes.spines.right": False, "pdf.fonttype": 42})
    paths = []
    for model in analysis["models"]:
        groups = sorted([g for g in analysis["groups"] if g["model"] == model and g["kind"] == "matched"],
                        key=lambda g: list(PLUGIN_LABELS).index(g["plugin"]))
        figure, axes = plt.subplots(1, 2, figsize=(10.6, 4.2), constrained_layout=True)
        has_compatibility_profile = any(p["model"] == model and p.get("prompt_profile") for p in analysis["protocols"])
        baseline_label = "Baseline (shared compat. prompt)" if has_compatibility_profile else "Original NanoAgent"
        arm_styles = ((-0.19, "baseline", "#6B7E94", baseline_label),
                      (0.19, "modified", "#218A85", "Verified-result reuse"))
        for axis, metric, title in zip(axes, ("total_tokens", "wall_s"),
                                       ("Tokens per four-request sequence", "Seconds per four-request sequence"), strict=True):
            for offset, arm, color, _ in arm_styles:
                for index, group in enumerate(groups):
                    value = group["arms"][arm]["metrics"][metric]
                    if value["missing"] or value["mean"] is None:
                        axis.text(index + offset, 0, "N/A", rotation=90, va="bottom", ha="center")
                        continue
                    axis.bar(index + offset, value["mean"], width=0.36, color=color,
                             yerr=value["sample_sd"] or 0, capsize=3)
            axis.set_xticks(range(len(groups)), [PLUGIN_LABELS[g["plugin"]] for g in groups])
            axis.set_title(title, loc="left", weight="bold")
            axis.set_ylim(bottom=0)
            if metric == "total_tokens" and has_compatibility_profile:
                axis.set_ylim(top=axis.get_ylim()[1] * 1.25)
            axis.grid(axis="y", alpha=0.18)
            axis.set_axisbelow(True)
        axes[0].legend(handles=[Patch(facecolor=color, label=label) for _, _, color, label in arm_styles],
                       frameon=False, fontsize=10)
        environment = analysis.get("environments", {}).get(model, "not_recorded")
        figure.suptitle(f"{model} | {environment}\n50% repeat workload; means ± sample SD, n = 5 per task and arm", fontsize=11)
        stem = "main-comparison-" + hashlib.sha256(model.encode()).hexdigest()[:8]
        for extension in ("png", "pdf"):
            path = destination / f"{stem}.{extension}"
            figure.savefig(path, dpi=220, bbox_inches="tight")
            paths.append(str(path))
        plt.close(figure)
    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--comparison-root", type=Path, action="append", required=True)
    parser.add_argument("--task0-root", type=Path, default=ROOT / "final/evidence/task0-app")
    parser.add_argument("--supplementary-root", type=Path, action="append", default=[])
    parser.add_argument("--incomplete-probe-root", type=Path, action="append", default=[],
                        help="retain an interrupted real collection as a separate reliability/compatibility probe")
    parser.add_argument("--interruption-root", type=Path, default=ROOT / "final/evidence/interruptions")
    parser.add_argument("--dataset", type=Path, default=ROOT / "final/datasets")
    parser.add_argument("--output", type=Path, default=ROOT / "final/report/analysis")
    parser.add_argument("--allow-partial", action="store_true")
    parser.add_argument("--no-plots", action="store_true")
    args = parser.parse_args()
    analysis = analyze(args.comparison_root, args.task0_root, args.dataset, args.allow_partial,
                       args.supplementary_root, args.incomplete_probe_root, args.interruption_root)
    args.output.mkdir(parents=True, exist_ok=True)
    analysis["figures"] = [] if args.no_plots else plots(analysis, args.output)
    (args.output / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    write_csv(args.output / "task0.csv", analysis["task0"])
    write_csv(args.output / "supplementary-exploration.csv", analysis["supplementary_exploration"])
    write_csv(args.output / "episodes.csv", analysis["episodes"])
    write_csv(args.output / "failures.csv", analysis["failures"])
    probe_rows = []
    for probe in analysis["incomplete_probes"]:
        for record in probe["requests"]:
            row = {k: record[k] for k in ("collection_id", "collection_path", "model", "execution_environment", "plugin", "sequence_id", "arm",
                                         "request_index", "request_role", "success", "history_hit", "model_calls", "wall_s")}
            row.update({k: record["usage"][k]["value"] for k in FIELDS})
            row.update(failure_stage=record["failure_stage"], failure=json.dumps(record["failure"]),
                       evidence_path=record["evidence_path"], phase=probe["phase"])
            probe_rows.append(row)
    write_csv(args.output / "incomplete-probe-requests.csv", probe_rows)
    sensitivity_rows = []
    for sensitivity in analysis["session_sensitivity"]:
        for name in ("primary", "sensitivity"):
            group = sensitivity[name]
            sensitivity_rows.append({"model": group["model"], "plugin": group["plugin"], "analysis": name,
                                     "trials_per_arm": group["arms"]["baseline"]["sequences"],
                                     "excluded_sequences": "" if name == "primary" else ";".join(sensitivity["excluded_sequence_ids"]),
                                     **{f"{metric}_paired_reduction_{stat}": values[stat]
                                        for metric, values in group["paired_percent_reduction"].items()
                                        for stat in ("mean", "sample_sd", "min", "max")}})
    write_csv(args.output / "session-sensitivity.csv", sensitivity_rows)
    request_rows = []
    for r in analysis["requests"]:
        row = {k: r[k] for k in ("collection_id", "collection_path", "model", "plugin", "sequence_id", "sequence_kind", "trial", "family", "arm",
                                 "request_index", "request_role", "success", "history_hit", "model_calls", "wall_s")}
        row.update({k: r["usage"][k]["value"] for k in FIELDS})
        row["execution_environment"] = r.get("execution_environment", "not_recorded")
        row.update(failure_stage=r.get("failure_stage"), failure=json.dumps(r.get("failure")),
                   evidence_path=r["evidence_path"], evidence_sha256=r["evidence_sha256"])
        request_rows.append(row)
    write_csv(args.output / "requests.csv", request_rows)
    print(json.dumps({"complete": analysis["complete"], "requests": analysis["request_count"],
                      "successes": analysis["success_count"], "failures": len(analysis["failures"]),
                      "models": analysis["models"], "analysis": str(args.output / "analysis.json")}))


if __name__ == "__main__":
    main()
