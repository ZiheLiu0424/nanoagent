"""Offline budget/identity tests: all HTTP replies and keys are synthetic."""
import asyncio
import copy
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "final/experiment"))
    module = importlib.import_module("openrouter_gateway")
    key = tmp_path / "synthetic.key"
    # Construct a deterministic dummy locally; no account credential is embedded.
    key.write_text("sk-or-v1-" + ("offline-fixture-" * 3))
    key.chmod(0o600)
    model = {"id": module.MODEL, "canonical_slug": module.MODEL, "context_length": 1048576,
             "pricing": {"prompt": "0.0000001", "completion": "0.0000004"},
             "top_provider": {"max_completion_tokens": 65535},
             "supported_parameters": ["tools", "tool_choice", "max_tokens"]}
    account = {"limit": 0.5, "usage": 0, "limit_remaining": 0.5, "limit_reset": None}
    calls = []

    def fetch(path, credential=None):
        calls.append(path)
        if path == "/models":
            assert credential is None
            return {"data": [copy.deepcopy(model)]}
        assert path == "/key" and credential == key.read_text()
        return {"data": copy.deepcopy(account)}

    gateways = []

    def build(**kwargs):
        gateway = module.OpenRouterGateway.from_key_file(key, tmp_path / "cost-ledger.json",
                                                        fetch=fetch, **kwargs)
        gateways.append(gateway)
        return gateway

    yield module, key, model, account, calls, build
    for gateway in gateways:
        gateway.close()


def test_preflight_is_explicit_direct_provider_and_never_calls_model(setup):
    module, key, model, account, calls, build = setup
    gateway = build()
    assert calls == ["/models", "/key"]
    assert gateway.attempt_id is None
    assert gateway.execution_environment == "independent_openrouter_api"
    assert gateway.base_url == "https://openrouter.ai/api/v1"
    assert key.read_text() not in repr(gateway)
    assert gateway.protocol_metadata()["platform_experiment"] is False
    assert "key_fingerprint" not in gateway.protocol_metadata()


@pytest.mark.parametrize("changes", [
    {"limit": None}, {"limit": 1}, {"limit": 0}, {"limit": True},
    {"limit_reset": "daily"}, {"usage": float("nan")}, {"limit_remaining": None},
])
def test_missing_unbounded_resetting_or_invalid_key_budget_rejected(setup, changes):
    module, key, model, account, calls, build = setup
    account.update(changes)
    with pytest.raises((ValueError, module.BudgetExceeded)):
        build()
    assert all(path in {"/models", "/key"} for path in calls)


@pytest.mark.parametrize("value", ["0.51", "1", "0", "NaN", "Infinity", True])
def test_run_budget_cannot_exceed_reserved_half_dollar(setup, value):
    module, key, model, account, calls, build = setup
    with pytest.raises(ValueError):
        build(run_budget=value)
    assert not calls


def test_live_model_id_and_capabilities_are_required(setup):
    module, key, model, account, calls, build = setup
    model["id"] = "other/model"
    with pytest.raises(ValueError, match="absent"):
        build()
    model["id"] = module.MODEL
    model["supported_parameters"] = ["max_tokens"]
    with pytest.raises(ValueError, match="tool-calling"):
        build()
    assert "/key" not in calls


def test_each_dispatch_refreshes_key_budget_and_returns_public_audit(setup):
    module, key, model, account, calls, build = setup
    gateway = build()
    first = asyncio.run(gateway.before_call([{"role": "user", "content": "offline"}], []))
    account.update(usage=0.02, limit_remaining=0.48)
    second = asyncio.run(gateway.before_call([], []))
    assert calls.count("/key") == 3
    assert first["allowed"] and second["run_spent_observed_usd"] == "0.02"
    assert key.read_text() not in json.dumps(second)
    state = json.loads(gateway.ledger_path.read_text())
    assert len(state["checks"]) == 2 and state["initial_usage_usd"] == "0"


def test_small_remaining_allowance_rejects_before_dispatch_and_records_denial(setup):
    module, key, model, account, calls, build = setup
    gateway = build()
    account.update(usage=0.499, limit_remaining=0.001)
    with pytest.raises(module.BudgetExceeded, match="reservation"):
        asyncio.run(gateway.before_call([], []))
    assert json.loads(gateway.ledger_path.read_text())["checks"][-1]["allowed"] is False


def test_resume_keeps_original_spend_baseline_and_rejects_rollback(setup):
    module, key, model, account, calls, build = setup
    first = build()
    account.update(usage=0.02, limit_remaining=0.48)
    first.finalize()
    first.close()
    second = build()
    audit = asyncio.run(second.before_call([], []))
    assert audit["run_spent_observed_usd"] == "0.02"
    account.update(usage=0.01, limit_remaining=0.49)
    with pytest.raises(module.BudgetExceeded, match="rollback"):
        asyncio.run(second.before_call([], []))


def test_concurrent_process_cannot_share_budget_ledger(setup):
    module, key, model, account, calls, build = setup
    build()
    with pytest.raises(RuntimeError, match="another process"):
        build()


def test_key_file_requires_owner_only_permissions_and_no_symlink(setup, tmp_path):
    module, key, model, account, calls, build = setup
    key.chmod(0o644)
    with pytest.raises(ValueError, match="owner-only"):
        build()
    key.chmod(0o600)
    alias = tmp_path / "alias.key"
    alias.symlink_to(key)
    with pytest.raises(OSError):
        module.read_private_key(alias)
    assert not calls


def test_final_snapshot_at_exact_cap_is_recorded_but_another_call_is_blocked(setup):
    module, key, model, account, calls, build = setup
    gateway = build()
    account.update(usage=0.5, limit_remaining=0)
    assert gateway.finalize()["observed_spend_usd"] == "0.5"
    with pytest.raises(module.BudgetExceeded, match="spending cap"):
        asyncio.run(gateway.before_call([], []))


def test_model_pricing_change_cannot_silently_mix_resume_protocol(setup):
    module, key, model, account, calls, build = setup
    first = build()
    first.close()
    model["pricing"]["prompt"] = "0.0000002"
    with pytest.raises(ValueError, match="identity changed"):
        build()


@pytest.fixture
def supplementary(setup, tmp_path, monkeypatch):
    module, key, model, account, calls, build = setup
    gateway = build()
    monkeypatch.setattr(module, "source_identity", lambda: {"selected_source_sha256": "b" * 64})
    args = SimpleNamespace(settings=ROOT / "final/experiment/exploration.json", plugins=ROOT / "plugins",
                           output=tmp_path / "supplementary")
    seen = []

    async def execute(case, settings, destination, trial, actual_gateway):
        seen.append((case["plugin"], trial, actual_gateway))
        destination.mkdir(parents=True)
        (destination / "model-calls.json").write_text(json.dumps([{"synthetic_fixture": True}]))
        return {"phase": "task0", "case_id": case["case_id"], "plugin": case["plugin"], "task": case["task"],
                "trial": trial, "model": actual_gateway.model, "input_sha256": case["input_sha256"],
                "plugin_source_sha256": case["plugin_source_sha256"], "settings_sha256": module.digest(settings),
                "original_harness": module.source_identity(), "success": True, "model_calls": 1,
                "failure_stage": None, "failure": None}

    monkeypatch.setattr(module, "execute_one", execute)
    return module, args, gateway, seen, execute


def test_supplementary_runs_five_uncached_trial_one_cases_and_resumes(supplementary):
    module, args, gateway, seen, execute = supplementary
    first = asyncio.run(module.explore(args, gateway))
    second = asyncio.run(module.explore(args, gateway))
    assert len(first) == len(second) == len(seen) == 5
    assert {row[0] for row in seen} == set(module.TASKS)
    assert all(row[1] == 1 and row[2] is gateway for row in seen)
    assert all(row["phase"] == "supplementary_baseline_post_implementation" for row in first)
    assert not list(args.output.rglob("history"))
    assert json.loads((args.output / "batch.json").read_text())["complete"] is True
    for record in args.output.glob("trial-01/*/result.json"):
        assert json.loads(record.read_text())["phase"] == "supplementary_baseline_post_implementation"


def test_supplementary_partial_blocks_before_any_dispatch(supplementary):
    module, args, gateway, seen, execute = supplementary
    (args.output / "trial-01/pc-coverage-timeline").mkdir(parents=True)
    with pytest.raises(ValueError, match="partial supplementary"):
        asyncio.run(module.explore(args, gateway))
    assert not seen


def test_supplementary_budget_failure_retained_and_stops_future_cases(supplementary, monkeypatch):
    module, args, gateway, seen, execute = supplementary

    async def denied(*arguments):
        result = await execute(*arguments)
        result.update(success=False, failure_stage="model_admission", admission_failure=True,
                      failure={"type": "BudgetExceeded", "message": "synthetic budget guard"})
        return result

    monkeypatch.setattr(module, "execute_one", denied)
    with pytest.raises(RuntimeError, match="budget"):
        asyncio.run(module.explore(args, gateway))
    with pytest.raises(RuntimeError, match="budget"):
        asyncio.run(module.explore(args, gateway))
    assert len(seen) == 1
    assert len(list(args.output.glob("trial-01/*/supplementary.json"))) == 1
