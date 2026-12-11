"""Offline orchestration regressions; synthetic records are NOT model evidence.

Every run replaces the gateway and task dispatcher. No credentials, model,
network, or oracle answers are used by this file.
"""

import asyncio
import copy
import hashlib
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = "pc-coverage-timeline"


@pytest.fixture
def controller(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "final/experiment"))
    module = importlib.import_module("comparison")
    from final.experiment.baseline import Redactor
    gateway = SimpleNamespace(model="offline/synthetic-model", attempt_id="offline-orchestration",
                              redactor=Redactor())
    monkeypatch.setattr(module.Gateway, "from_environment", lambda: gateway)
    monkeypatch.setattr(module, "source_identity", lambda: {
        "version": "offline", "selected_source_sha256": "b" * 64})
    monkeypatch.setattr(module, "tree_digest", lambda path: "a" * 64)
    return module


@pytest.fixture
def fixture_run(tmp_path, controller, monkeypatch):
    c = controller
    dataset = tmp_path / "dataset"
    dataset.mkdir()
    plugins = tmp_path / "plugins"
    (plugins / PLUGIN).mkdir(parents=True)
    rows = [dict(case_id=f"case-{index}", plugin=PLUGIN, task="resolve-coverage",
                 family="offline-fixture", arguments={"value": index}) for index in range(2)]
    for row in rows:
        row["input_sha256"] = c.digest(row["arguments"])
    (dataset / "evaluation.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    (dataset / "controls.jsonl").write_text("")
    plan = {
        "paired_sequences": [dict(sequence_id="fixture-0", model_slot="model_1", plugin=PLUGIN,
                                  trial=0, arm_order=["baseline", "modified"],
                                  case_ids=["case-0", "case-0", "case-1", "case-1"],
                                  roles=["cold", "exact_repeat", "changed", "changed_repeat"])],
        "zero_repeat_controls": [],
    }

    def freeze():
        (dataset / "plan.json").write_text(json.dumps(plan))
        files = {}
        for name in ("plan.json", "evaluation.jsonl", "controls.jsonl"):
            data = (dataset / name).read_bytes()
            files[name] = {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        (dataset / "manifest.json").write_text(json.dumps({"files": files}))

    freeze()
    settings = {"temperature": 0, "max_tokens": 16}
    config = tmp_path / "settings.json"
    config.write_text(json.dumps({"settings": settings}))
    args = SimpleNamespace(action="run", dataset=dataset, plugins=plugins, settings=config,
                           output=tmp_path / "evidence", model_slot="model_1", sequence=None)
    seen = []

    async def dispatch(case, actual_settings, destination, trial, gateway, arm, cache):
        seen.append(dict(case=copy.deepcopy(case), settings=copy.deepcopy(actual_settings),
                         destination=destination, trial=trial, arm=arm,
                         cache_directory=cache.directory, cache_enabled=cache.enabled))
        destination.mkdir(parents=True, exist_ok=False)
        (destination / "model-calls.json").write_text(json.dumps([
            {"synthetic_fixture": True, "error": None}, {"synthetic_fixture": True, "error": None}]))
        return dict(case_id=case["case_id"], plugin=case["plugin"], task=case["task"], trial=trial,
                    model=gateway.model, input_sha256=case["input_sha256"],
                    plugin_source_sha256=case["plugin_source_sha256"],
                    settings=actual_settings, settings_sha256=c.digest(actual_settings),
                    original_harness=c.source_identity(), arm=arm, success=True,
                    failure=None, failure_stage=None, history_hit=False, model_calls=2, wall_s=0.1,
                    output={"synthetic_fixture": True}, verdict={"valid": True, "score": 1})

    monkeypatch.setattr(c, "one", dispatch)
    return SimpleNamespace(c=c, args=args, rows=rows, plan=plan, freeze=freeze, seen=seen, dispatch=dispatch)


def test_frozen_real_plan_counts_without_gateway(controller, monkeypatch, capsys):
    def forbidden():
        pytest.fail("plan must not inspect live credentials")
    monkeypatch.setattr(controller.Gateway, "from_environment", forbidden)
    args = SimpleNamespace(action="plan", dataset=ROOT / "final/datasets", plugins=ROOT / "plugins",
                           settings=ROOT / "final/experiment/exploration.json", output=Path("unused"),
                           model_slot="model_1", sequence=None)
    asyncio.run(controller.run(args))
    output = json.loads(capsys.readouterr().out)
    assert (output["sequences"], output["positions"], output["model_calls_made"]) == (30, 210, 0)


def test_paired_schedule_preserves_inputs_settings_and_isolates_caches(fixture_run):
    f = fixture_run
    extra = copy.deepcopy(f.plan["paired_sequences"][0])
    extra.update(sequence_id="fixture-1", trial=1, arm_order=["modified", "baseline"])
    f.plan["paired_sequences"].append(extra)
    f.freeze()
    asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 16
    assert [row["arm"] for row in f.seen] == ["baseline"] * 4 + ["modified"] * 8 + ["baseline"] * 4
    assert len({row["cache_directory"] for row in f.seen}) == 4
    for offset in (0, 8):
        left, right = f.seen[offset:offset + 4], f.seen[offset + 4:offset + 8]
        assert [(r["case"], r["settings"], r["trial"]) for r in left] == [
            (r["case"], r["settings"], r["trial"]) for r in right]
    assert all(row["cache_enabled"] == (row["arm"] == "modified") for row in f.seen)


def test_resume_never_repeats_completed_dispatch(fixture_run):
    f = fixture_run
    asyncio.run(f.c.run(f.args))
    asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8


def test_explicit_gateway_is_recorded_without_opening_rush_credentials(fixture_run, monkeypatch):
    f = fixture_run
    gateway = f.c.Gateway.from_environment()
    gateway.execution_environment = "independent_openrouter_api"
    gateway.attempt_id = None
    monkeypatch.setattr(f.c.Gateway, "from_environment", lambda: pytest.fail("must use supplied gateway"))
    asyncio.run(f.c.run(f.args, gateway=gateway))
    protocol = json.loads((f.args.output / "protocol.json").read_text())
    assert protocol["execution_environment"] == "independent_openrouter_api"
    for path in f.args.output.glob("*/*/request-*/comparison.json"):
        assert json.loads(path.read_text())["execution_environment"] == "independent_openrouter_api"


def test_partial_request_is_not_silently_reissued(fixture_run):
    f = fixture_run
    partial = f.args.output / "fixture-0/baseline/request-00"
    partial.mkdir(parents=True)
    (partial / "events.jsonl").write_text('{"event":"synthetic dispatch started"}\n')
    with pytest.raises(ValueError, match="partial"):
        asyncio.run(f.c.run(f.args))
    assert not f.seen


def test_changed_settings_rejected_before_resume(fixture_run):
    f = fixture_run
    asyncio.run(f.c.run(f.args))
    f.args.settings.write_text(json.dumps({"settings": {"temperature": 1, "max_tokens": 16}}))
    with pytest.raises(ValueError, match="protocol|config"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8


def test_zero_repeat_control_without_trial_is_schedulable(fixture_run):
    f = fixture_run
    f.plan["paired_sequences"] = []
    # This matches the dataset generator's actual control schema.
    f.plan["zero_repeat_controls"] = [dict(sequence_id="fixture-control", model_slot="model_1",
        plugin=PLUGIN, case_ids=["case-1"], roles=["unique_control"])]
    f.freeze()
    asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 2
    assert {row["arm"] for row in f.seen} == {"baseline", "modified"}


@pytest.mark.parametrize("filename", ["evaluation.jsonl", "controls.jsonl", "plan.json"])
def test_manifest_mismatch_rejected_before_dispatch(fixture_run, filename):
    f = fixture_run
    path = f.args.dataset / filename
    # Whitespace preserves JSON semantics but is a changed frozen artifact.
    path.write_text(path.read_text() + "\n")
    with pytest.raises(ValueError, match="manifest|hash|digest|frozen"):
        asyncio.run(f.c.run(f.args))
    assert not f.seen


@pytest.mark.parametrize("field,replacement", [
    ("case_id", "different-case"), ("plugin", "pc-payment-ledger"),
    ("task", "other-task"), ("model", "other/model"),
    ("plugin_source_sha256", "c" * 64), ("arm", "modified"),
    ("request_index", 3), ("sequence_id", "other-sequence"),
])
def test_resume_rejects_mismatched_record_identity(fixture_run, field, replacement):
    f = fixture_run
    asyncio.run(f.c.run(f.args))
    path = f.args.output / "fixture-0/baseline/request-00/comparison.json"
    value = json.loads(path.read_text())
    value[field] = replacement
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="resume|evidence|identity|mismatch"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8


def test_admission_failure_is_retained_and_blocks_resume(fixture_run, monkeypatch):
    f = fixture_run

    async def failed(*args):
        result = await f.dispatch(*args)
        result.update(success=False, failure_stage="model_request",
                      failure={"type": "SyntheticError", "message": "402 insufficient credit"})
        return result

    monkeypatch.setattr(f.c, "one", failed)
    with pytest.raises(RuntimeError, match="admission|budget"):
        asyncio.run(f.c.run(f.args))
    retained = f.args.output / "fixture-0/baseline/request-00/comparison.json"
    assert json.loads(retained.read_text())["success"] is False
    assert len(f.seen) == 1
    with pytest.raises(RuntimeError, match="admission|budget"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 1, "resume must stop before another synthetic dispatch"


def test_first_episode_rejects_preexisting_history(fixture_run):
    f = fixture_run
    f.plan["paired_sequences"][0]["arm_order"] = ["modified", "baseline"]
    f.freeze()
    history = f.args.output / "fixture-0/modified/history"
    history.mkdir(parents=True)
    (history / ("a" * 64 + ".json")).write_text('{"synthetic_fixture":true}')
    with pytest.raises(ValueError, match="history|cache|empty|preexisting"):
        asyncio.run(f.c.run(f.args))
    assert not f.seen


def test_exception_before_task_dispatch_leaves_blocking_partial_record(fixture_run, monkeypatch):
    f = fixture_run

    async def broken(*args):
        raise OSError("synthetic verifier infrastructure error")

    monkeypatch.setattr(f.c, "one", broken)
    with pytest.raises(OSError, match="synthetic"):
        asyncio.run(f.c.run(f.args))
    partial = f.args.output / "fixture-0/baseline/request-00"
    marker = json.loads((partial / "controller-error.json").read_text())
    assert marker["model_calls"] is None
    assert not (partial / "comparison.json").exists()
    with pytest.raises(ValueError, match="partial"):
        asyncio.run(f.c.run(f.args))
    assert not f.seen


def test_resume_rejects_cache_modified_after_completed_record(fixture_run):
    f = fixture_run
    asyncio.run(f.c.run(f.args))
    cache = f.args.output / "fixture-0/modified/history"
    cache.mkdir(parents=True)
    (cache / ("a" * 64 + ".json")).write_text('{"synthetic_fixture":true}')
    with pytest.raises(ValueError, match="history cache changed"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8


def test_resume_rejects_hole_before_later_completed_request(fixture_run):
    f = fixture_run
    asyncio.run(f.c.run(f.args))
    first = f.args.output / "fixture-0/baseline/request-00"
    (first / "comparison.json").unlink()
    (first / "model-calls.json").unlink()
    first.rmdir()
    with pytest.raises(ValueError, match="prefix"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8


def test_underlying_admission_error_stops_even_if_top_level_error_is_generic(fixture_run, monkeypatch):
    f = fixture_run

    async def failed(case, settings, destination, *rest):
        result = await f.dispatch(case, settings, destination, *rest)
        result.update(success=False, model_calls=1,
                      failure={"type": "TaskNotSubmitted", "message": "No submission"})
        (destination / "model-calls.json").write_text(json.dumps([
            {"error": {"type": "SyntheticHTTPError", "message": "401 unauthorized"}}]))
        return result

    monkeypatch.setattr(f.c, "one", failed)
    with pytest.raises(RuntimeError, match="admission"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 1


@pytest.mark.parametrize("stage", ["setup", "runtime_import"])
def test_infrastructure_failure_stops_and_blocks_resume(fixture_run, monkeypatch, stage):
    f = fixture_run

    async def failed(*args):
        result = await f.dispatch(*args)
        result.update(success=False, failure_stage=stage,
                      failure={"type": "SyntheticSetupError", "message": "missing runtime"})
        return result

    monkeypatch.setattr(f.c, "one", failed)
    with pytest.raises(RuntimeError, match="infrastructure"):
        asyncio.run(f.c.run(f.args))
    with pytest.raises(RuntimeError, match="infrastructure"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 1


def test_resume_rejects_count_different_from_raw_measurement_trace(fixture_run):
    f = fixture_run
    asyncio.run(f.c.run(f.args))
    path = f.args.output / "fixture-0/baseline/request-00/comparison.json"
    value = json.loads(path.read_text())
    value["model_calls"] = 0
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="model-call count mismatch"):
        asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8


def test_verifier_feedback_about_credits_is_not_a_provider_budget_error(fixture_run, monkeypatch):
    f = fixture_run

    async def failed(*args):
        result = await f.dispatch(*args)
        result.update(success=False, failure_stage="verifier_rejection",
                      failure={"type": "InvalidVerdict", "message": "ledger credit mismatch"})
        return result

    monkeypatch.setattr(f.c, "one", failed)
    asyncio.run(f.c.run(f.args))
    assert len(f.seen) == 8
    assert len(list(f.args.output.glob("*/*/request-*/comparison.json"))) == 8


@pytest.fixture
def wrapper(tmp_path, controller, monkeypatch):
    """Test the real cache wrapper with explicitly synthetic executor/verifiers."""
    import slimconfig
    from nanoagent import plugin
    from nanoagent.plugin import verifier

    c = controller
    accepted = verifier.Verification(True, 1, "offline fixture", {})
    rejected = verifier.Verification(False, 0, "offline fixture rejection", {})
    task = SimpleNamespace(input_type=dict, output_type=dict, tools=["offline-validator"])
    monkeypatch.setattr(plugin, "load_manifest", lambda path: SimpleNamespace(task=lambda name: task))
    monkeypatch.setattr(slimconfig, "build_output", lambda value, schema: value)
    monkeypatch.setattr(verifier, "verify_input", lambda *args: accepted)
    verified = []

    def verify(*args):
        verified.append(args[3])
        return accepted if args[3] == {"synthetic_value": 1} else rejected

    monkeypatch.setattr(verifier, "verify_task", verify)
    calls = []
    failure = {"enabled": False}

    async def execute(case, settings, destination, trial, gateway):
        calls.append(destination)
        destination.mkdir(parents=True)
        return {"success": not failure["enabled"], "wall_s": 0.01,
                "output": {"synthetic_value": 1},
                "verdict": (rejected if failure["enabled"] else accepted).to_dict(),
                "model_calls": 7, "model_time_s": 0.007, "usage": {"synthetic_fixture": True}}

    monkeypatch.setattr(c, "execute_one", execute)
    case = dict(case_id="offline", plugin=PLUGIN, task="resolve-coverage", arguments={"fixture": 1},
                input_sha256=c.digest({"fixture": 1}), plugin_source_sha256="a" * 64,
                plugin_path=tmp_path / "plugin")
    cache = c.VerifiedHistory(tmp_path / "history", enabled=True)
    return SimpleNamespace(c=c, case=case, settings={"temperature": 0}, cache=cache,
                           gateway=c.Gateway.from_environment(), calls=calls, verified=verified,
                           failure=failure, root=tmp_path)


def invoke(w, number, arm="modified"):
    return asyncio.run(w.c.one(w.case, w.settings, w.root / f"request-{number}", 0,
                              w.gateway, arm, w.cache))


def test_wrapper_hit_reverifies_and_dispatches_no_executor(wrapper):
    w = wrapper
    cold = invoke(w, 0)
    hit = invoke(w, 1)
    assert cold["history_reason"] == "absent" and cold["model_calls"] == 7
    assert hit["history_hit"] and hit["model_calls"] == 0 and hit["model_time_s"] == 0
    assert len(w.calls) == 1 and w.verified == [{"synthetic_value": 1}]
    assert hit["usage"]["prompt_tokens"]["value"] == 0


def test_wrapper_corrupt_hit_falls_back_and_retains_executor_count(wrapper):
    w = wrapper
    invoke(w, 0)
    entry = next(w.cache.directory.glob("*.json"))
    entry.write_text("{not json")
    result = invoke(w, 1)
    assert not result["history_hit"] and result["history_reason"] == "corrupt_entry"
    assert result["model_calls"] == 7 and len(w.calls) == 2


def test_wrapper_failure_is_not_stored_and_baseline_never_uses_history(wrapper):
    w = wrapper
    w.failure["enabled"] = True
    result = invoke(w, 0)
    assert result["success"] is False and not list(w.cache.directory.glob("*.json"))
    w.failure["enabled"] = False
    invoke(w, 1)
    baseline = invoke(w, 2, arm="baseline")
    assert not baseline["history_hit"] and baseline["model_calls"] == 7
    assert len(w.calls) == 3 and not w.verified
