"""Offline launcher tests. Fake child processes never dispatch model calls."""

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from final.tools import run_rush_batch as batch


def state(name, completed=0, blocked=None):
    return {"sequence_id": name, "kind": "matched", "arm_order": ["baseline", "modified"],
            "positions": 8, "completed": completed, "failed_completed": 0, "pending": 8 - completed,
            "recorded_model_calls": 18 if completed == 8 else 0,
            "worst_additional_calls": (8 - completed) * 8, "blocked": blocked}


def test_real_plan_has_original_order_and_separate_controls():
    plan = json.loads((Path(__file__).resolve().parents[1] / "datasets/plan.json").read_text())
    sequences = batch.ordered_sequences(plan, "model_1")
    assert len(sequences) == 30
    assert sequences[0]["sequence_id"] == "model_1.pc-coverage-timeline.t0"
    assert sequences[0]["arm_order"] == plan["paired_sequences"][0]["arm_order"]
    assert [row["kind"] for row in sequences] == ["matched"] * 25 + ["zero_repeat"] * 5


def test_admission_uses_worst_calls_not_observed_eighteen():
    pending = state("next")
    assert batch.admission_reason(pending, 126, 200, 8, 2000, 900) is None
    assert batch.admission_reason(pending, 144, 200, 8, 2000, 900) == "session_call_headroom"
    assert batch.admission_reason(pending, 0, 200, 8, 899, 900) == "session_time_headroom"
    pending["blocked"] = "partial request"
    assert batch.admission_reason(pending, 0, 200, 8, 2000, 900) == "partial_or_invalid_evidence"


def fixture(tmp_path):
    output = tmp_path / "evidence"
    output.mkdir()
    protocol = {"original_harness": {"version": "test"}}
    batch.write_json(output / "protocol.json", protocol)
    args = SimpleNamespace(output=output, session_id="synthetic-session", session_call_limit=200,
                           session_calls_used=30, session_seconds_left=2000, reserve_calls=8,
                           minimum_seconds=900, sequence_limit=2, python=Path("python"),
                           comparison=Path("comparison.py"), dataset=Path("dataset"), plugins=Path("plugins"),
                           settings=Path("settings.json"), model_slot="model_1")
    context = {"protocol": protocol, "protocol_sha256": batch.sha256(output / "protocol.json"),
               "controller": SimpleNamespace(source_identity=lambda: protocol["original_harness"])}
    return args, context


def test_completed_prefix_is_skipped_and_each_child_gets_one_sequence(tmp_path, monkeypatch):
    args, context = fixture(tmp_path)
    done = {"old"}
    launched = []

    def inspect(*_):
        return {"blocked": None, "sequences": [state(name, 8 if name in done else 0)
                                                for name in ("old", "next", "last")]}

    def child(command, *, check):
        assert check is False
        sequence = command[command.index("--sequence") + 1]
        assert sequence not in done
        launched.append(sequence)
        done.add(sequence)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(batch, "inspect_progress", inspect)
    monkeypatch.setattr(batch.subprocess, "run", child)
    assert batch.run_batch(args, context) == 0
    assert launched == ["next", "last"]
    receipt = json.loads(next((args.output / "_batch_launcher").glob("*.json")).read_text())
    assert receipt["session_calls_used_known"] == 66  # 30 actual earlier session calls + 18 + 18.
    assert len(receipt["sequence_runs"]) == 2


def test_partial_request_prevents_any_child_dispatch(tmp_path, monkeypatch):
    args, context = fixture(tmp_path)
    monkeypatch.setattr(batch, "inspect_progress", lambda *_: {
        "blocked": None, "sequences": [state("unfinished", blocked="retained partial")]})

    def forbidden(*args, **kwargs):
        raise AssertionError("a partial request must never be silently retried")

    monkeypatch.setattr(batch.subprocess, "run", forbidden)
    assert batch.run_batch(args, context) == 1
    receipt = json.loads(next((args.output / "_batch_launcher").glob("*.json")).read_text())
    assert receipt["stop_reason"] == "partial_or_invalid_evidence"
    assert receipt["sequence_runs"] == []


def test_failed_child_stops_and_keeps_unknown_partial_calls(tmp_path, monkeypatch):
    args, context = fixture(tmp_path)
    called = []

    def inspect(*_):
        return {"blocked": None, "sequences": [state("unfinished", blocked="partial" if called else None)]}

    def child(*args, **kwargs):
        called.append(True)
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(batch, "inspect_progress", inspect)
    monkeypatch.setattr(batch.subprocess, "run", child)
    assert batch.run_batch(args, context) == 1
    assert len(called) == 1
    receipt = json.loads(next((args.output / "_batch_launcher").glob("*.json")).read_text())
    assert receipt["sequence_runs"][0]["partial_calls_unknown"] is True
    assert receipt["stop_reason"] == "child_failure_or_partial_evidence"


def test_real_venv_child_retains_prefix_and_pth_imports(tmp_path):
    venv = tmp_path / "runtime-venv"
    subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", "--symlinks", str(venv)], check=True)
    python = venv / "bin/python"
    assert python.is_symlink()
    purelib = Path(subprocess.check_output([str(python), "-I", "-c",
                                           "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip())
    dependencies = tmp_path / "linked-runtime"
    dependencies.mkdir()
    (dependencies / "batch_runtime_probe.py").write_text("MARKER = 'linked-runtime-retained'\n")
    (purelib / "batch_runtime.pth").write_text(str(dependencies) + "\n")
    probe = tmp_path / "probe.py"
    probe.write_text("import json,sys,batch_runtime_probe\n"
                     "print(json.dumps({'prefix':sys.prefix,'marker':batch_runtime_probe.MARKER}))\n")
    args = SimpleNamespace(python=python, comparison=probe, dataset=tmp_path, plugins=tmp_path,
                           settings=tmp_path / "settings.json", output=tmp_path / "output", model_slot="model_1")
    batch.normalize_paths(args)
    assert args.python == python.absolute()
    assert args.python != python.resolve()
    result = subprocess.run(batch.command_for(args, "synthetic-sequence"), check=True, text=True, capture_output=True)
    observed = json.loads(result.stdout)
    assert Path(observed["prefix"]).resolve() == venv.resolve()
    assert observed["marker"] == "linked-runtime-retained"
