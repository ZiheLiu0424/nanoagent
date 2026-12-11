"""Paired real-model baseline/history experiment; oracle files are never loaded."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import re
import time
from pathlib import Path

from baseline import (
    PROMPT_PROFILE,
    Gateway,
    digest,
    execute_one,
    read_json,
    source_identity,
    totals,
    tree_digest,
    utcnow,
    write_json,
)
from history import TASKS, HistoryIdentity, InvalidCachedOutput, VerifiedHistory

VERSION = "policycheck-final-history/0.2.0-gemini-compat"


def jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line]


def cases_from(folder, plugins):
    cases = {}
    for name in ("evaluation.jsonl", "controls.jsonl"):
        for row in jsonl(folder / name):
            if digest(row["arguments"]) != row["input_sha256"]:
                raise ValueError("dataset input hash mismatch")
            if row["case_id"] in cases:
                raise ValueError("duplicate case identity")
            if TASKS.get(row["plugin"]) != row["task"]:
                raise ValueError("dataset must use an audited main task")
            plugin_path = (plugins / row["plugin"]).resolve()
            cases[row["case_id"]] = {**row, "plugin_path": plugin_path,
                                      "plugin_source_sha256": tree_digest(plugin_path)}
    return cases


def verify_dataset(folder):
    """Validate only public inputs and plan; never open an oracle artifact."""
    manifest = read_json(folder / "manifest.json")
    hashes = {}
    for name in ("evaluation.jsonl", "controls.jsonl", "plan.json"):
        data = (folder / name).read_bytes()
        actual = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        if manifest.get("files", {}).get(name) != actual:
            raise ValueError(f"dataset manifest hash/length mismatch: {name}")
        hashes[name] = actual
    return hashes


def source_files():
    return {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("comparison.py", "baseline.py", "history.py", "openrouter_gateway.py")}


def execution_environment(gateway):
    return getattr(gateway, "execution_environment", "rush_harness_official_gateway")


def history_snapshot(directory):
    if directory.is_symlink():
        raise ValueError("history cache directory must not be a symlink")
    files = {}
    if directory.exists():
        for path in directory.iterdir():
            if path.name == ".lock":
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError("unsafe history cache artifact")
            files[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest(files), bool(files)


def admission_failure(result, destination):
    # Task-verifier feedback can mention ledger "credits"; only model errors
    # are evidence of provider admission failure.
    errors = [result.get("failure")] if result.get("failure_stage") == "model_request" else []
    calls_path = destination / "model-calls.json"
    if calls_path.exists():
        errors.extend(call.get("error") for call in read_json(calls_path))
    failure_text = json.dumps(errors).lower()
    return (result.get("admission_failure") is True
            or re.search(r"\b(?:401|402)\b", failure_text) is not None
            or any(word in failure_text for word in ("insufficient", "budget", "credit", "unauthorized")))


def stop_for_failure(result, destination):
    if admission_failure(result, destination):
        raise RuntimeError("provider admission/budget failure retained; further paid calls stopped")
    if result.get("success") is False and result.get("failure_stage") in {"setup", "runtime_import"}:
        raise RuntimeError("infrastructure setup/runtime_import failure retained; further calls stopped")


def verify_measurements(result, destination):
    path = destination / "model-calls.json"
    if not path.exists():
        raise ValueError("resume evidence missing model-call measurement trace")
    calls = read_json(path)
    if type(calls) is not list or len(calls) != result["model_calls"]:
        raise ValueError("resume evidence model-call count mismatch")
    if result.get("history_hit") is True and (result["arm"] != "modified" or calls):
        raise ValueError("resume evidence history hit has model-call activity")


def identity_fields(case, settings, sequence, index, role, arm, gateway, harness):
    return {"phase": "paired_comparison", "case_id": case["case_id"],
            "plugin": case["plugin"], "task": case["task"], "trial": sequence["trial"],
            "input_sha256": case["input_sha256"], "plugin_source_sha256": case["plugin_source_sha256"],
            "model": gateway.model, "settings": settings, "settings_sha256": digest(settings),
            "execution_environment": execution_environment(gateway),
            "original_harness": harness, "arm": arm, "sequence_id": sequence["sequence_id"],
            "sequence_kind": sequence["kind"], "request_index": index, "request_role": role,
            "family": case["family"]}


def verify_record(result, expected):
    if any(key not in result or digest(result[key]) != digest(value) for key, value in expected.items()):
        raise ValueError("resume evidence identity mismatch")
    if (type(result.get("success")) is not bool or type(result.get("model_calls")) is not int
            or result["model_calls"] < 0 or type(result.get("wall_s")) not in (float, int)
            or not math.isfinite(result["wall_s"]) or result["wall_s"] < 0):
        raise ValueError("resume evidence measurement mismatch")


def preflight_episode(episode, sequence, arm, cases, settings, gateway, harness):
    """Check the complete resume prefix before allowing any new dispatch."""
    missing = False
    last = None
    for index, (case_id, role) in enumerate(zip(sequence["case_ids"], sequence["roles"], strict=True)):
        destination = episode / f"request-{index:02d}"
        final = destination / "comparison.json"
        if not final.exists():
            missing = True
            if destination.exists():
                raise ValueError(f"partial request requires inspection before resume: {destination.name}")
            continue
        if missing:
            raise ValueError("resume evidence is not a contiguous completed prefix")
        last = read_json(final)
        verify_record(last, identity_fields(cases[case_id], settings, sequence, index, role, arm, gateway, harness))
        verify_measurements(last, destination)
        stop_for_failure(last, destination)
    snapshot, nonempty = history_snapshot(episode / "history")
    if last is None and nonempty:
        raise ValueError("first episode must start with an empty history cache")
    if last is not None and last.get("history_snapshot_sha256") != snapshot:
        raise ValueError("resume history cache changed since its completed evidence record")


async def one(case, settings, destination, trial, gateway, arm, cache):
    start = time.perf_counter()
    metadata = {"phase": "paired_comparison", "arm": arm, "history_hit": False,
                "history_reason": "disabled", "history_lookup_s": 0.0,
                "history_verifier_s": 0.0, "history_store_s": 0.0,
                "execution_environment": execution_environment(gateway), "prompt_profile": PROMPT_PROFILE}
    identity = None
    found = None
    if arm == "modified":
        from nanoagent.plugin import load_manifest
        from nanoagent.plugin.verifier import verify_input, verify_task
        from slimconfig import build_output

        if tree_digest(case["plugin_path"]) != case["plugin_source_sha256"]:
            raise ValueError("plugin source changed after plan was frozen")
        manifest = load_manifest(case["plugin_path"])
        task = manifest.task(case["task"])
        identity = HistoryIdentity(case["plugin"], case["task"], case["arguments"],
                                   case["plugin_source_sha256"], gateway.model,
                                   {**settings, "execution_environment": execution_environment(gateway), "prompt_profile": PROMPT_PROFILE},
                                   VERSION + ":" + source_identity()["selected_source_sha256"])
        verifier_workspace = cache.directory.parent / "verification-workspace"
        verifier_workspace.mkdir(parents=True, exist_ok=True)

        def input_check():
            build_output(case["arguments"], task.input_type)
            return verify_input(manifest, task.tools[0], case["arguments"])

        def output_check(output):
            try:
                build_output(output, task.output_type)
            except (ValueError, TypeError) as error:
                raise InvalidCachedOutput(str(error)) from error
            return verify_task(manifest, case["task"], case["arguments"], output,
                               None, verifier_workspace)

        found = cache.lookup(identity, validate_input=input_check, verify_output=output_check)
        metadata.update(history_hit=found.hit, history_reason=found.reason,
                        history_lookup_s=found.lookup_s, history_verifier_s=found.verifier_s)
    if found is not None and found.hit:
        destination.mkdir(parents=True, exist_ok=False)
        result = {"schema": "policycheck.comparison-evidence/v1", "mode": "verified_history",
                  "case_id": case["case_id"], "plugin": case["plugin"], "task": case["task"],
                  "trial": trial, "started_at": utcnow(), "finished_at": utcnow(),
                  "input_sha256": case["input_sha256"], "plugin_source_sha256": case["plugin_source_sha256"],
                  "settings": settings, "settings_sha256": digest(settings), "model": gateway.model,
                  "rush_attempt_id": gateway.attempt_id, "success": True,
                  "failure_stage": None, "failure": None, "output": found.output,
                  "verdict": found.verdict.to_dict(), "model_calls": 0,
                  "model_time_s": 0.0, "usage": totals([]),
                  "usage_note": "No model object was constructed or request dispatched on this independently verified hit.",
                  "original_harness": source_identity()}
        write_json(destination / "input.json", case["arguments"], gateway.redactor)
        write_json(destination / "model-calls.json", [], gateway.redactor)
        write_json(destination / "hit-verification.json", result["verdict"], gateway.redactor)
    else:
        result = await execute_one(case, settings, destination, trial, gateway)
        result["task_runner_wall_s"] = result["wall_s"]
        if arm == "modified" and result["success"]:
            store_start = time.perf_counter()
            stored = cache.store(identity, result["output"], result["verdict"])
            metadata.update(history_store_s=time.perf_counter() - store_start,
                            history_stored=stored.stored, history_store_reason=stored.reason)
    result.update(metadata)
    result["wall_s"] = time.perf_counter() - start
    result["finished_at"] = utcnow()
    write_json(destination / "result.json", result, gateway.redactor)
    return result


async def run(args, gateway=None):
    cfg = read_json(args.settings)
    settings = cfg["settings"]
    dataset_files = verify_dataset(args.dataset)
    plan = read_json(args.dataset / "plan.json")
    cases = cases_from(args.dataset, args.plugins)
    sequences = [dict(s, kind="matched") for s in plan["paired_sequences"] if s["model_slot"] == args.model_slot]
    # Single-fresh controls have their own declared denominator, outside five repeated matched trials.
    for control_index, s in enumerate(plan.get("zero_repeat_controls", [])):
        if s["model_slot"] == args.model_slot:
            sequences.append({"arm_order": ["baseline", "modified"] if control_index % 2 == 0
                              else ["modified", "baseline"], "trial": 0, **s, "kind": "zero_repeat"})
    seen_sequences = set()
    for sequence in sequences:
        name = sequence["sequence_id"]
        if (name in seen_sequences or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
                or name in (".", "..")):
            raise ValueError("duplicate or unsafe sequence identity")
        seen_sequences.add(name)
        if (sorted(sequence["arm_order"]) != ["baseline", "modified"]
                or len(sequence["case_ids"]) != len(sequence["roles"])
                or not sequence["case_ids"] or type(sequence["trial"]) is not int):
            raise ValueError("invalid paired sequence schedule")
        if any(case_id not in cases for case_id in sequence["case_ids"]):
            raise ValueError("unknown case in schedule")
    if args.sequence:
        sequences = [s for s in sequences if s["sequence_id"] == args.sequence]
    if not sequences:
        raise ValueError("no requested experiment sequences")
    if args.action == "plan":
        print(json.dumps({"sequences": len(sequences), "positions": sum(len(s["case_ids"]) * 2 for s in sequences),
                          "model_slot": args.model_slot, "settings": settings, "model_calls_made": 0}))
        return
    gateway = Gateway.from_environment() if gateway is None else gateway
    args.output.mkdir(parents=True, exist_ok=True)
    harness = source_identity()
    code_files = source_files()
    experiment = {"schema": "policycheck.paired-protocol/v1", "version": VERSION,
                  "model": gateway.model, "model_slot": args.model_slot,
                  "execution_environment": execution_environment(gateway),
                  "prompt_profile": PROMPT_PROFILE,
                  "gateway_metadata": gateway.protocol_metadata() if hasattr(gateway, "protocol_metadata") else None,
                  "settings": settings, "dataset_manifest_sha256": hashlib.sha256((args.dataset / "manifest.json").read_bytes()).hexdigest(),
                  "dataset_files": dataset_files, "plan_sha256": digest(plan), "original_harness": harness,
                  "controller_sha256": code_files["comparison.py"],
                  "baseline_sha256": code_files["baseline.py"], "history_sha256": code_files["history.py"],
                  "independent_gateway_sha256": code_files["openrouter_gateway.py"],
                  "sources": {c["plugin"]: c["plugin_source_sha256"] for c in cases.values()}}
    protocol_path = args.output / "protocol.json"
    if protocol_path.exists():
        if read_json(protocol_path) != experiment:
            raise ValueError("experiment source/config changed; do not combine different protocols")
    else:
        write_json(protocol_path, experiment, gateway.redactor)
    # A narrowed --sequence must not bypass an admission failure elsewhere in this protocol.
    for saved in args.output.glob("*/*/request-*/comparison.json"):
        stop_for_failure(read_json(saved), saved.parent)
    for sequence in sequences:
        for arm in sequence["arm_order"]:
            preflight_episode(args.output / sequence["sequence_id"] / arm, sequence, arm,
                              cases, settings, gateway, harness)
    for sequence in sequences:
        for arm in sequence["arm_order"]:
            episode = args.output / sequence["sequence_id"] / arm
            cache = VerifiedHistory(episode / "history", enabled=(arm == "modified"), max_entries=16)
            for index, (case_id, role) in enumerate(zip(sequence["case_ids"], sequence["roles"], strict=True)):
                case = cases[case_id]
                destination = episode / f"request-{index:02d}"
                final_record = destination / "comparison.json"
                if final_record.exists():
                    continue
                if destination.exists():
                    raise ValueError(f"partial request requires inspection before resume: {destination.name}")
                if source_identity() != harness or source_files() != code_files:
                    raise ValueError("experiment source changed during execution; protocol is frozen")
                try:
                    result = await one(case, settings, destination, sequence["trial"], gateway, arm, cache)
                    result.update(phase="paired_comparison", sequence_id=sequence["sequence_id"],
                                  sequence_kind=sequence["kind"], request_index=index,
                                  request_role=role, family=case["family"],
                                  execution_environment=execution_environment(gateway))
                    verify_record(result, identity_fields(case, settings, sequence, index, role, arm, gateway, harness))
                    verify_measurements(result, destination)
                    result["history_snapshot_sha256"] = history_snapshot(cache.directory)[0]
                    result["admission_failure"] = admission_failure(result, destination)
                    write_json(final_record, result, gateway.redactor)
                except BaseException as error:
                    # A cache/verifier/controller error can occur before execute_one creates its folder.
                    # Preserve a partial marker, never manufacture zero calls or a completed result.
                    destination.mkdir(parents=True, exist_ok=True)
                    write_json(destination / "controller-error.json", {
                        "time": utcnow(), "error": {"type": type(error).__name__, "message": str(error)},
                        "model_calls": None, "note": "Inspect existing model-calls/result artifacts; this request is incomplete."
                    }, gateway.redactor)
                    raise
                print(json.dumps({"sequence": sequence["sequence_id"], "arm": arm, "request": index,
                                  "success": result["success"], "hit": result["history_hit"],
                                  "calls": result["model_calls"], "wall_s": round(result["wall_s"], 3),
                                  "failure": result["failure"]}), flush=True)
                stop_for_failure(result, destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["plan", "run"])
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--settings", type=Path, default=Path(__file__).with_name("exploration.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-slot", default="model_1", choices=["model_1", "model_2"])
    parser.add_argument("--sequence")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
