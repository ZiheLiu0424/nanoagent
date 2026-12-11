"""Run bounded, ordered RUSH batches through the unchanged comparison --sequence CLI.

plan is read-only and never reads credentials or dispatches a model request. run
requires operator-supplied actual session limits; it does not read RUSH_REQUEST.
Existing completed requests are checked by the frozen controller and never rerun.
Partial/admission-failed evidence is retained and blocks automatic continuation.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import math
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n")


def ordered_sequences(plan, model_slot):
    sequences = [dict(row, kind="matched") for row in plan["paired_sequences"] if row["model_slot"] == model_slot]
    for index, row in enumerate(plan.get("zero_repeat_controls", [])):
        if row["model_slot"] == model_slot:
            sequences.append({"arm_order": ["baseline", "modified"] if index % 2 == 0 else ["modified", "baseline"],
                              "trial": 0, **row, "kind": "zero_repeat"})
    return sequences


def load_context(args):
    # Reuse the frozen controller's own validations; importing it dispatches no model.
    sys.path.insert(0, str(args.comparison.resolve().parent))
    spec = importlib.util.spec_from_file_location("policycheck_frozen_batch_controller", args.comparison)
    controller = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(controller)
    plan = controller.read_json(args.dataset / "plan.json")
    settings = controller.read_json(args.settings)["settings"]
    dataset = controller.verify_dataset(args.dataset)
    cases = controller.cases_from(args.dataset, args.plugins)
    protocol_path = args.output / "protocol.json"
    protocol = controller.read_json(protocol_path) if protocol_path.exists() else None
    if protocol is not None:
        expected = {
            "model_slot": args.model_slot, "settings": settings, "dataset_files": dataset,
            "dataset_manifest_sha256": sha256(args.dataset / "manifest.json"), "plan_sha256": controller.digest(plan),
            "sources": {case["plugin"]: case["plugin_source_sha256"] for case in cases.values()},
        }
        hashes = controller.source_files()
        expected.update(controller_sha256=hashes["comparison.py"], baseline_sha256=hashes["baseline.py"],
                        history_sha256=hashes["history.py"], independent_gateway_sha256=hashes["openrouter_gateway.py"])
        for name, value in expected.items():
            if protocol.get(name) != value:
                raise ValueError(f"frozen protocol mismatch: {name}")
        if protocol.get("execution_environment") != "rush_harness_official_gateway":
            raise ValueError("this launcher is only for official RUSH sessions")
    return {"controller": controller, "plan": plan, "settings": settings, "cases": cases,
            "protocol": protocol, "protocol_sha256": sha256(protocol_path) if protocol is not None else None,
            "sequences": ordered_sequences(plan, args.model_slot)}


def inspect_progress(context, output):
    from types import SimpleNamespace

    controller, protocol = context["controller"], context["protocol"]
    global_block = None
    if protocol is not None:
        gateway = SimpleNamespace(model=protocol["model"], execution_environment=protocol["execution_environment"])
        for saved in output.glob("*/*/request-*/comparison.json"):
            try:
                controller.stop_for_failure(controller.read_json(saved), saved.parent)
            except (RuntimeError, ValueError) as error:
                global_block = str(error)
                break
    states = []
    for sequence in context["sequences"]:
        completed = calls = failed = 0
        missing_seen = False
        problem = None
        for arm in sequence["arm_order"]:
            episode = output / sequence["sequence_id"] / arm
            if protocol is not None:
                try:
                    controller.preflight_episode(episode, sequence, arm, context["cases"], context["settings"],
                                                 gateway, protocol["original_harness"])
                except (ValueError, RuntimeError, OSError) as error:
                    problem = str(error)
            for index in range(len(sequence["case_ids"])):
                destination = episode / f"request-{index:02d}"
                final = destination / "comparison.json"
                if final.exists():
                    record = controller.read_json(final)
                    if missing_seen:
                        problem = "completed requests are not a contiguous prefix in planned arm order"
                    completed += 1
                    calls += record["model_calls"]
                    failed += int(record["success"] is False)
                else:
                    missing_seen = True
                    if destination.exists():
                        problem = f"partial request retained: {sequence['sequence_id']}/{arm}/{destination.name}"
        positions = len(sequence["case_ids"]) * 2
        states.append({"sequence_id": sequence["sequence_id"], "kind": sequence["kind"], "arm_order": sequence["arm_order"],
                       "positions": positions, "completed": completed, "failed_completed": failed,
                       "pending": positions - completed, "recorded_model_calls": calls,
                       "worst_additional_calls": (positions - completed) * context["settings"]["max_model_calls"],
                       "blocked": problem})
    unfinished_seen = False
    for state in states:
        if unfinished_seen and state["completed"]:
            global_block = "later sequences contain observations after an unfinished earlier sequence; inspect schedule provenance"
        if state["pending"]:
            unfinished_seen = True
    return {"blocked": global_block, "sequences": states,
            "completed_sequences": sum(row["pending"] == 0 for row in states),
            "completed_requests": sum(row["completed"] for row in states),
            "failed_completed_requests": sum(row["failed_completed"] for row in states),
            "recorded_model_calls": sum(row["recorded_model_calls"] for row in states)}


def admission_reason(state, calls_used, call_limit, reserve_calls, seconds_left, minimum_seconds):
    if state["blocked"]:
        return "partial_or_invalid_evidence"
    if calls_used + state["worst_additional_calls"] > call_limit - reserve_calls:
        return "session_call_headroom"
    if seconds_left < minimum_seconds:
        return "session_time_headroom"
    return None


def command_for(args, sequence_id):
    return [str(args.python), str(args.comparison), "run", "--dataset", str(args.dataset),
            "--plugins", str(args.plugins), "--settings", str(args.settings), "--output", str(args.output),
            "--model-slot", args.model_slot, "--sequence", sequence_id]


def normalize_paths(args):
    for name in ("comparison", "dataset", "plugins", "settings", "output"):
        setattr(args, name, getattr(args, name).resolve())
    # A venv Python is commonly a symlink to its base interpreter. Resolving it
    # would discard the venv's sys.prefix and .pth-installed runtime/dependencies.
    args.python = args.python.absolute()


def run_batch(args, context):
    if context["protocol"] is None:
        raise ValueError("run requires an existing frozen protocol from the original comparison controller")
    if context["controller"].source_identity() != context["protocol"]["original_harness"]:
        raise ValueError("installed runtime differs from the frozen protocol")
    for name in ("session_id", "session_call_limit", "session_calls_used", "session_seconds_left"):
        if getattr(args, name) is None:
            raise ValueError(f"run requires the actual session value --{name.replace('_', '-')}")
    if args.session_call_limit <= args.reserve_calls or not 0 <= args.session_calls_used < args.session_call_limit:
        raise ValueError("invalid actual session call allowance")
    if args.session_seconds_left <= 0:
        raise ValueError("session is already at/past its supplied deadline")
    directory = args.output / "_batch_launcher"
    directory.mkdir(exist_ok=True)
    receipt_path = directory / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8] + ".json")
    receipt = {"schema": "policycheck.rush-batch/v1", "session_id": args.session_id, "started_at": utcnow(),
               "protocol_sha256": context["protocol_sha256"], "launcher_sha256": sha256(Path(__file__)),
               "initial_session_calls_used": args.session_calls_used, "session_call_limit": args.session_call_limit,
               "initial_session_seconds_left": args.session_seconds_left, "reserve_calls": args.reserve_calls,
               "minimum_seconds_to_start_sequence": args.minimum_seconds, "sequence_limit": args.sequence_limit,
               "time_guard_note": "start guard, not a proof that the whole sequence fits its worst-case duration",
               "sequence_runs": [], "stop_reason": None}
    start = time.monotonic()
    calls_used = args.session_calls_used
    write_json(receipt_path, receipt)
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            for _ in range(args.sequence_limit):
                progress = inspect_progress(context, args.output)
                if progress["blocked"]:
                    receipt["stop_reason"] = "protocol_blocked"
                    receipt["blocking_reason"] = progress["blocked"]
                    break
                pending = next((state for state in progress["sequences"] if state["pending"] or state["blocked"]), None)
                if pending is None:
                    receipt["stop_reason"] = "all_complete"
                    break
                seconds_left = args.session_seconds_left - (time.monotonic() - start)
                reason = admission_reason(pending, calls_used, args.session_call_limit,
                                          args.reserve_calls, seconds_left, args.minimum_seconds)
                if reason:
                    receipt["stop_reason"] = reason
                    receipt["next_sequence"] = pending
                    break
                if sha256(args.output / "protocol.json") != context["protocol_sha256"]:
                    raise ValueError("frozen protocol changed during batch")
                record = {"sequence_id": pending["sequence_id"], "started_at": utcnow(),
                          "calls_used_before": calls_used, "seconds_left_before": seconds_left,
                          "worst_additional_calls": pending["worst_additional_calls"], "exit_code": None}
                receipt["sequence_runs"].append(record)
                write_json(receipt_path, receipt)
                completed = subprocess.run(command_for(args, pending["sequence_id"]), check=False)
                after = inspect_progress(context, args.output)
                current = next(state for state in after["sequences"] if state["sequence_id"] == pending["sequence_id"])
                delta = current["recorded_model_calls"] - pending["recorded_model_calls"]
                if delta < 0:
                    raise ValueError("completed evidence disappeared or model-call counts decreased")
                calls_used += delta
                record.update(exit_code=completed.returncode, finished_at=utcnow(), recorded_additional_calls=delta,
                              progress_after=current, session_calls_used_known=calls_used,
                              partial_calls_unknown=bool(current["blocked"]))
                write_json(receipt_path, receipt)
                if completed.returncode or current["blocked"] or current["pending"] or after["blocked"]:
                    receipt["stop_reason"] = "child_failure_or_partial_evidence"
                    break
            else:
                receipt["stop_reason"] = "sequence_limit"
        except BaseException as error:
            receipt["stop_reason"] = "launcher_interrupted_or_failed"
            receipt["error"] = {"type": type(error).__name__, "message": str(error)}
            raise
        finally:
            receipt.update(finished_at=utcnow(), elapsed_s=time.monotonic() - start, session_calls_used_known=calls_used)
            write_json(receipt_path, receipt)
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    print(json.dumps({"receipt": str(receipt_path), "stop_reason": receipt["stop_reason"],
                      "session_calls_used_known": calls_used, "sequences_launched": len(receipt["sequence_runs"])}))
    return 1 if receipt["stop_reason"] in {"protocol_blocked", "partial_or_invalid_evidence",
                                           "child_failure_or_partial_evidence"} else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run"))
    parser.add_argument("--python", type=Path, default=Path(sys.executable))
    parser.add_argument("--comparison", type=Path, default=Path(__file__).resolve().parents[1] / "experiment/comparison.py")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--settings", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-slot", choices=("model_1", "model_2"), default="model_1")
    parser.add_argument("--sequence-limit", type=int, default=8)
    parser.add_argument("--session-id")
    parser.add_argument("--session-call-limit", type=int)
    parser.add_argument("--session-calls-used", type=int)
    parser.add_argument("--session-seconds-left", type=float)
    parser.add_argument("--reserve-calls", type=int, default=8)
    parser.add_argument("--minimum-seconds", type=float, default=900)
    args = parser.parse_args()
    if args.sequence_limit < 1 or args.reserve_calls < 0 or args.minimum_seconds <= 0:
        parser.error("batch size and time guard must be positive; reserve calls must be nonnegative")
    if not math.isfinite(args.minimum_seconds) or (args.session_seconds_left is not None
                                                   and not math.isfinite(args.session_seconds_left)):
        parser.error("session time values must be finite")
    normalize_paths(args)
    context = load_context(args)
    if args.action == "plan":
        print(json.dumps({"model_calls_made": 0, "protocol_sha256": context["protocol_sha256"],
                          **inspect_progress(context, args.output)}, indent=2))
        return 0
    return run_batch(args, context)


if __name__ == "__main__":
    raise SystemExit(main())
