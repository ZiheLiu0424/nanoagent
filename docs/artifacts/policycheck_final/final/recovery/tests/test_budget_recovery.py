"""Offline v3 budget recovery: synthetic keys/responses; no provider requests."""

import asyncio
import copy
import hashlib
import importlib.util
import json
import sys
from collections import deque
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def setup(tmp_path, monkeypatch):
    def load(name, filename):
        spec = importlib.util.spec_from_file_location(name, ROOT / "final/recovery/v3" / filename)
        module = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, module)
        spec.loader.exec_module(module)
        return module

    baseline = load("baseline", "baseline.py")
    module = load("v3_budget_test_module", "openrouter_gateway.py")
    key = tmp_path / "synthetic.key"
    key.write_text("sk-or-v1-" + "offline-fixture-" * 3)
    key.chmod(0o600)
    model = {"id": module.MODEL, "canonical_slug": module.MODEL, "context_length": 1048576,
             "pricing": {"prompt": "0.0000001", "completion": "0.0000004"},
             "top_provider": {"max_completion_tokens": 65535},
             "supported_parameters": ["tools", "tool_choice", "max_tokens"]}
    state = {"schema": "policycheck.independent-openrouter-budget/v1", "model": module.MODEL,
             "execution_environment": module.ENVIRONMENT, "run_budget_usd": "0.50",
             "key_fingerprint": hashlib.sha256(key.read_bytes()).hexdigest(),
             "model_metadata_sha256": module.digest(model), "created_at": "original-test-phase",
             "initial_usage_usd": "0.01", "checks": [{"usage_usd": "0.10", "fixture": True}],
             "latest_snapshot": {"usage_usd": "0.10", "limit_usd": "0.5", "remaining_usd": "0.4",
                                 "limit_reset": None}}
    prior = tmp_path / "original-budget.json"
    prior.write_text(json.dumps(state))
    prior_bytes = prior.read_bytes()
    ledger = tmp_path / "new-phase/cost-ledger.json"
    calls, sleeps, gateways = [], [], []
    replies = deque()
    overrides = {}

    def fetch(path, credential=None):
        calls.append(path)
        if path == "/models":
            assert credential is None
            return {"data": [copy.deepcopy(model)]}
        assert path == "/key" and credential == key.read_text()
        assert replies, "unexpected additional API read; never fall back to the network"
        value = replies.popleft()
        if isinstance(value, Exception):
            raise value
        data = {"limit": 0.5, "usage": value, "limit_remaining": 0.5 - float(value), "limit_reset": None,
                "unrelated_private_label": key.read_text()}
        data.update(overrides)
        return {"data": data}

    def make(values, *, use_prior=True, **kwargs):
        replies.extend(values)
        gateway = module.OpenRouterGateway.from_key_file(
            key, ledger, fetch=fetch, sleep=sleeps.append,
            prior_ledger_path=prior if use_prior else None, **kwargs)
        gateways.append(gateway)
        return gateway

    yield SimpleNamespace(module=module, baseline=baseline, key=key, model=model, state=state,
                          prior=prior, prior_bytes=prior_bytes, ledger=ledger, calls=calls, sleeps=sleeps,
                          replies=replies, overrides=overrides, make=make)
    for gateway in gateways:
        gateway.close()
    assert prior.read_bytes() == prior_bytes, "original budget evidence must never be changed"


def observations(setup):
    path = setup.ledger.with_name("budget-observations.jsonl")
    return [json.loads(line) for line in path.read_text().splitlines()]


class ScriptedModel:
    def __init__(self):
        self.dispatched = 0

    async def query(self, messages, tools, **kwargs):
        self.dispatched += 1
        return SimpleNamespace(content="offline", tool_calls=[], usage={"prompt_tokens": 1,
                              "completion_tokens": 1, "total_tokens": 2})


def measured_query(setup, gateway):
    original = ScriptedModel()
    events = []
    measured = setup.baseline.MeasuredModel(original, 8, lambda event, data: events.append((event, data)),
                                            gateway.before_call)
    return original, measured, events


def test_constructor_recovers_only_after_prior_highwater_and_preserves_consumption(setup):
    gateway = setup.make([0.08, 0.09, 0.11])
    assert setup.sleeps == [1, 2]
    state = json.loads(setup.ledger.read_text())
    assert state["initial_usage_usd"] == "0.01"
    assert state["checks"] == setup.state["checks"]
    assert state["highwater_usage_usd"] == state["latest_snapshot"]["usage_usd"] == "0.11"
    assert state["inherited_from"]["ledger_sha256"] == hashlib.sha256(setup.prior_bytes).hexdigest()
    assert [row["decision"] for row in observations(setup)] == ["rollback_retry", "rollback_retry", "monotonic_snapshot"]
    assert gateway.protocol_metadata()["budget_policy"]["rollback_retry_delays_s"] == [1, 2, 4]


def test_persistent_constructor_rollback_is_bounded_and_does_not_reset_ledger(setup):
    with pytest.raises(setup.module.BudgetExceeded, match="persistent usage rollback"):
        setup.make([0.09] * 4)
    assert setup.calls == ["/models", "/key", "/key", "/key", "/key"]
    assert setup.sleeps == [1, 2, 4]
    assert [row["decision"] for row in observations(setup)] == ["rollback_retry"] * 3 + ["rollback_stop"]
    state = json.loads(setup.ledger.read_text())
    assert state["initial_usage_usd"] == "0.01" and state["highwater_usage_usd"] == "0.10"
    assert state["latest_snapshot"] == setup.state["latest_snapshot"]
    assert state["checks"] == setup.state["checks"]


def test_transient_dispatch_rollback_rereads_key_but_dispatches_model_once(setup):
    gateway = setup.make([0.10, 0.08, 0.09, 0.12])
    original, measured, events = measured_query(setup, gateway)
    asyncio.run(measured.query([{"role": "user", "content": "offline"}], []))
    assert setup.sleeps == [1, 2]
    assert original.dispatched == len(measured.calls) == 1
    assert [name for name, _ in events].count("measurement.model.started") == 1
    state = json.loads(setup.ledger.read_text())
    assert state["initial_usage_usd"] == "0.01"
    assert state["checks"][-1]["run_spent_observed_usd"] == "0.11"
    assert state["highwater_usage_usd"] == "0.12"


def test_persistent_dispatch_rollback_never_dispatches_or_records_a_fake_call(setup):
    gateway = setup.make([0.10] + [0.09] * 4)
    original, measured, events = measured_query(setup, gateway)
    with pytest.raises(setup.module.BudgetExceeded, match="persistent usage rollback"):
        asyncio.run(measured.query([], []))
    assert setup.sleeps == [1, 2, 4]
    assert original.dispatched == 0 and measured.calls == []
    assert measured.admission_failure["type"] == "BudgetExceeded"
    assert [name for name, _ in events] == ["measurement.admission.rejected"]
    state = json.loads(setup.ledger.read_text())
    assert state["checks"] == setup.state["checks"] and state["highwater_usage_usd"] == "0.10"


def test_finalize_uses_same_bounded_policy_and_keeps_original_usage_origin(setup):
    gateway = setup.make([0.10, 0.09, 0.13])
    result = gateway.finalize()
    assert setup.sleeps == [1]
    assert result["observed_spend_usd"] == "0.12"
    state = json.loads(setup.ledger.read_text())
    assert state["initial_usage_usd"] == "0.01" and state["highwater_usage_usd"] == "0.13"


@pytest.mark.parametrize("change", [
    {"limit": 0.51}, {"limit": None}, {"limit_reset": "daily"},
    {"limit_remaining": 0.9}, {"usage": 0.6}, {"usage": True},
])
def test_invalid_cap_or_snapshot_is_never_retried_or_used_to_dispatch(setup, change):
    setup.overrides.update(change)
    with pytest.raises((setup.module.BudgetExceeded, ValueError)):
        setup.make([0.09])
    assert setup.calls == ["/models", "/key"] and not setup.sleeps
    assert observations(setup)[0]["decision"] == "reject_without_retry"


def test_network_errors_are_not_reinterpreted_as_rollback_retries(setup):
    with pytest.raises(RuntimeError, match="synthetic unavailable"):
        setup.make([RuntimeError("synthetic unavailable")])
    assert setup.calls == ["/models", "/key"] and not setup.sleeps


def test_model_metadata_drift_is_rejected_before_any_key_snapshot(setup):
    setup.model["pricing"]["prompt"] = "0.0000002"
    with pytest.raises(ValueError, match="identity changed"):
        setup.make([])
    assert setup.calls == ["/models"] and not setup.ledger.exists()


def test_different_key_cannot_inherit_or_reset_prior_usage(setup):
    setup.key.write_text("sk-or-v1-" + "different-fixture-" * 3)
    with pytest.raises(ValueError, match="identity changed"):
        setup.make([])
    assert setup.calls == ["/models"] and not setup.ledger.exists()


def test_new_ledger_without_explicit_prior_is_rejected(setup):
    with pytest.raises(ValueError, match="cannot be reset"):
        setup.make([], use_prior=False)
    assert setup.calls == ["/models"] and not setup.ledger.exists()


def test_legacy_destination_is_not_mutated_in_place(setup):
    setup.ledger.parent.mkdir()
    setup.ledger.write_bytes(setup.prior_bytes)
    with pytest.raises(ValueError, match="refuses to mutate a legacy ledger"):
        setup.make([])
    assert setup.ledger.read_bytes() == setup.prior_bytes
    assert setup.calls == ["/models"]


def test_v3_restart_keeps_highwater_and_requires_no_new_initial_baseline(setup):
    first = setup.make([0.12])
    first.close()
    second = setup.make([0.11, 0.13], use_prior=False)
    assert setup.sleeps == [1]
    assert second._state["initial_usage_usd"] == "0.01"
    assert second._state["checks"] == setup.state["checks"]
    assert second._state["highwater_usage_usd"] == "0.13"


def test_insufficient_reservation_stops_dispatch_and_retains_highwater(setup):
    gateway = setup.make([0.10, 0.499])
    original, measured, events = measured_query(setup, gateway)
    with pytest.raises(setup.module.BudgetExceeded, match="reservation"):
        asyncio.run(measured.query([], []))
    assert original.dispatched == 0 and measured.calls == []
    state = json.loads(setup.ledger.read_text())
    assert state["checks"][-1]["allowed"] is False and state["highwater_usage_usd"] == "0.499"


def test_provider_remaining_cannot_override_cumulative_cap(setup):
    gateway = setup.make([0.10, 0.499])
    setup.overrides["limit_remaining"] = 0.5
    original, measured, events = measured_query(setup, gateway)
    with pytest.raises(setup.module.BudgetExceeded, match="reservation"):
        asyncio.run(measured.query([], []))
    assert original.dispatched == 0


def test_observations_never_log_key_or_unrelated_provider_fields(setup):
    setup.make([0.09, 0.10])
    raw = setup.ledger.with_name("budget-observations.jsonl").read_text()
    assert setup.key.read_text() not in raw
    assert "unrelated_private_label" not in raw and "key_fingerprint" not in raw
    assert len(observations(setup)) == 2


def test_budget_above_half_dollar_rejected_before_reading_or_fetching(setup):
    with pytest.raises(ValueError, match="<= USD 0.50"):
        setup.make([], run_budget="0.51")
    assert not setup.calls
