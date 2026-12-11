"""Explicit independent OpenRouter entry point; never impersonates a RUSH attempt.

Requires a dedicated, non-resetting provider key capped at <= USD 0.50. The
provider-enforced key cap is the hard bound; local per-request reservations are
conservative estimates, not billing measurements. No model request is made here:
the unchanged NanoAgent model dispatch is guarded by ``before_call``.
"""
from __future__ import annotations

import argparse
import asyncio
import fcntl
import hashlib
import json
import os
import stat
import tempfile
import time
import urllib.error
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path

from baseline import (
    PROMPT_PROFILE,
    TASKS,
    Redactor,
    digest,
    execute_one,
    load_plan,
    read_json,
    source_identity,
    utcnow,
    write_json,
)

BASE_URL = "https://openrouter.ai/api/v1"
MODEL = "google/gemini-2.5-flash-lite"
MAX_BUDGET = Decimal("0.50")
ENVIRONMENT = "independent_openrouter_api"
DEFAULT_KEY = Path("/private/tmp/policycheck-final-secrets/openrouter.key")
BUDGET_POLICY_ID = "monotonic-budget-bounded-key-reread/v1"
ROLLBACK_RETRY_DELAYS_S = (1, 2, 4)


class BudgetExceeded(RuntimeError):
    """A pre-dispatch budget check denied a request; it is not a model call."""


def money(value, name):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"missing or invalid {name}")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"invalid {name}") from None
    if not result.is_finite() or result < 0:
        raise ValueError(f"invalid {name}")
    return result


def read_private_key(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("OpenRouter key must be an owner-only regular file")
        key = stream.read(4097).strip()
    if len(key) > 4096 or not key.startswith("sk-or-") or any(char.isspace() for char in key):
        raise ValueError("invalid OpenRouter key file format")
    return key


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        raise RuntimeError("OpenRouter preflight refused an unexpected redirect")


def fetch_json(path, key=None):
    if path not in {"/models", "/key"}:
        raise ValueError("unsupported read-only OpenRouter endpoint")
    headers = {"Accept": "application/json"}
    if key is not None:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(BASE_URL + path, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"OpenRouter preflight HTTP {error.code}") from None
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        raise RuntimeError("OpenRouter preflight unavailable or invalid; no model request allowed") from None


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".budget-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class OpenRouterGateway:
    execution_environment = ENVIRONMENT
    model_identity_source = ("Explicit OpenRouter model ID checked against live /api/v1/models; "
                             "response model field is not independently captured")
    attempt_id = None
    model = MODEL
    base_url = BASE_URL

    def __repr__(self):
        return f"OpenRouterGateway(model={self.model!r}, execution_environment={ENVIRONMENT!r})"

    @classmethod
    def from_key_file(cls, key_path, ledger_path, *, max_output_tokens=16384,
                      run_budget="0.50", fetch=fetch_json, prior_ledger_path=None, sleep=time.sleep):
        self = cls()
        self.run_budget = money(run_budget, "run budget")
        if not 0 < self.run_budget <= MAX_BUDGET:
            raise ValueError("independent OpenRouter run budget must be > 0 and <= USD 0.50")
        if type(max_output_tokens) is not int or max_output_tokens < 1:
            raise ValueError("invalid max output tokens")
        self.max_output_tokens = max_output_tokens
        self.key = read_private_key(key_path)
        self.redactor = Redactor((self.key,))
        self._fetch = fetch
        self._sleep = sleep
        self.ledger_path = Path(ledger_path)
        self.observations_path = self.ledger_path.with_name("budget-observations.jsonl")
        models = fetch("/models")["data"]
        matches = [model for model in models if model.get("id") == MODEL]
        if len(matches) != 1:
            raise ValueError("required second model is absent or ambiguous in live OpenRouter /models")
        model = matches[0]
        if not {"tools", "tool_choice", "max_tokens"} <= set(model.get("supported_parameters", [])):
            raise ValueError("second model lacks required tool-calling parameters")
        maximum = model.get("top_provider", {}).get("max_completion_tokens")
        if type(maximum) is not int or max_output_tokens > maximum:
            raise ValueError("requested output cap exceeds live model capability")
        self.model_metadata = {name: model.get(name) for name in (
            "id", "canonical_slug", "context_length", "pricing", "top_provider", "supported_parameters")}
        self.prompt_price = money(model["pricing"]["prompt"], "prompt price")
        self.completion_price = money(model["pricing"]["completion"], "completion price")
        self.request_price = money(model["pricing"].get("request", "0"), "request price")
        self.context_length = model["context_length"]
        if type(self.context_length) is not int or self.context_length < 1:
            raise ValueError("invalid model context length")
        # Anonymous binding prevents a different key from resetting a persisted
        # run budget. It is never printed and cannot be used for authentication.
        self._key_fingerprint = hashlib.sha256(self.key.encode()).hexdigest()
        expected = {"schema": "policycheck.independent-openrouter-budget/v1", "model": MODEL,
                    "execution_environment": ENVIRONMENT, "run_budget_usd": str(self.run_budget),
                    "key_fingerprint": self._key_fingerprint,
                    "model_metadata_sha256": digest(self.model_metadata)}
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock_stream = (self.ledger_path.parent / (self.ledger_path.name + ".lock")).open("a")
        try:
            fcntl.flock(self._lock_stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self._lock_stream.close()
            raise RuntimeError("budget ledger is already used by another process") from None
        try:
            if self.ledger_path.exists():
                self._state = read_json(self.ledger_path)
                if self._state.get("budget_policy_id") != BUDGET_POLICY_ID:
                    raise ValueError("v3 refuses to mutate a legacy ledger; use a fresh destination and --prior-ledger")
            else:
                if prior_ledger_path is None:
                    raise ValueError("v3 requires --prior-ledger for a fresh destination; consumption cannot be reset")
                prior = Path(prior_ledger_path)
                if prior.is_symlink() or not prior.is_file():
                    raise ValueError("prior budget ledger must be a regular non-symlink file")
                prior_bytes = prior.read_bytes()
                self._state = json.loads(prior_bytes)
                self._state["budget_policy_id"] = BUDGET_POLICY_ID
                self._state["inherited_from"] = {"ledger_sha256": hashlib.sha256(prior_bytes).hexdigest(),
                                                  "inherited_at": utcnow()}
            if any(self._state.get(name) != value for name, value in expected.items()):
                raise ValueError("budget ledger identity changed; do not reset or combine runs")
            if not isinstance(self._state.get("checks"), list):
                raise ValueError("budget ledger checks are missing or malformed")
            # Load and bind the prior state before GET /key, including at startup.
            # Preserve initial usage and every old check; never rebaseline costs.
            self._state["highwater_usage_usd"] = str(self._highwater())
            atomic_json(self.ledger_path, self._state)
            initial = self._key_snapshot()
            self._validate_progress(initial)
            self._state["latest_snapshot"] = initial
            atomic_json(self.ledger_path, self._state)
        except BaseException:
            self.close()
            raise
        return self

    def _highwater(self):
        values = [money(self._state["initial_usage_usd"], "initial usage"),
                  money(self._state["latest_snapshot"]["usage_usd"], "previous usage")]
        if "highwater_usage_usd" in self._state:
            values.append(money(self._state["highwater_usage_usd"], "highwater usage"))
        values.extend(money(check["usage_usd"], "recorded usage") for check in self._state["checks"])
        return max(values)

    def _observation(self, value):
        # The ledger lock is held throughout initialization/dispatch/finalization.
        # Only numeric budget fields, public timestamps and sanitized errors enter
        # this append-only sidecar; never provider headers, key data or raw bodies.
        record = {"schema": "policycheck.budget-observation/v1", "policy_id": BUDGET_POLICY_ID,
                  "time": utcnow(), **value}
        payload = self.redactor.text(json.dumps(record, ensure_ascii=False, allow_nan=False)) + "\n"
        fd = os.open(self.observations_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

    def _key_snapshot(self):
        highwater = self._highwater()
        for retry_index, delay in enumerate((0, *ROLLBACK_RETRY_DELAYS_S)):
            if delay:
                self._sleep(delay)
            self._last_public_snapshot = None
            try:
                snapshot = self._key_snapshot_once()
            except Exception as error:
                self._observation({"retry_index": retry_index, "delay_before_s": delay,
                    "highwater_usage_usd": str(highwater), "snapshot": self._last_public_snapshot,
                    "decision": "reject_without_retry", "error": {"type": type(error).__name__, "message": str(error)}})
                raise
            usage = money(snapshot["usage_usd"], "current usage")
            rollback = usage < highwater
            self._observation({"retry_index": retry_index, "delay_before_s": delay,
                "highwater_usage_usd": str(highwater), "snapshot": snapshot,
                "decision": "rollback_retry" if rollback and retry_index < len(ROLLBACK_RETRY_DELAYS_S)
                            else "rollback_stop" if rollback else "monotonic_snapshot"})
            if not rollback:
                # Preserve the new highwater even if a later reservation/cap
                # decision stops this request; it must survive process restart.
                self._state["highwater_usage_usd"] = str(max(highwater, usage))
                atomic_json(self.ledger_path, self._state)
                return snapshot
        raise BudgetExceeded("budget guard observed persistent usage rollback after three bounded key rereads; paused")

    def _key_snapshot_once(self):
        data = self._fetch("/key", self.key)["data"]
        def public_number(value):
            try:
                return str(money(value, "snapshot value"))
            except ValueError:
                return "invalid_numeric_value"
        self._last_public_snapshot = {
            "checked_at": utcnow(), "limit_usd": public_number(data.get("limit")),
            "usage_usd": public_number(data.get("usage")),
            "remaining_usd": public_number(data.get("limit_remaining")),
            "limit_reset": None if "limit_reset" in data and data["limit_reset"] is None else "resetting_or_missing",
        }
        limit = money(data.get("limit"), "provider key limit")
        if not 0 < limit <= self.run_budget or "limit_reset" not in data or data["limit_reset"] is not None:
            raise BudgetExceeded("budget guard requires a non-resetting dedicated key capped at <= run budget <= USD 0.50")
        usage = money(data.get("usage"), "provider key usage")
        remaining = money(data.get("limit_remaining"), "provider remaining limit")
        if remaining > limit or usage > limit:
            raise BudgetExceeded("budget guard found exhausted or inconsistent provider key usage")
        effective = data.get("effective_budget")
        if effective is not None:
            remaining = min(remaining, money(effective.get("remaining_usd"), "effective budget remaining"))
        return {"checked_at": utcnow(), "limit_usd": str(limit), "usage_usd": str(usage),
                "remaining_usd": str(remaining), "limit_reset": None}

    def _validate_progress(self, snapshot, *, final=False):
        initial = money(self._state["initial_usage_usd"], "initial usage")
        usage = money(snapshot["usage_usd"], "current usage")
        if usage < self._highwater():
            raise BudgetExceeded("budget guard observed a usage rollback; inspect account before continuing")
        spent = usage - initial
        if spent >= self.run_budget and not final:
            raise BudgetExceeded("budget guard reached the independent run spending cap")
        return spent

    def _before_call_sync(self, messages, tools):
        snapshot = self._key_snapshot()
        spent = self._validate_progress(snapshot)
        # Text/tool JSON only. This conservative estimate is not claimed as an
        # exact token count; the non-reset provider cap remains the hard bound.
        wire_bytes = len(json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False,
                                   allow_nan=False).encode("utf-8"))
        prompt_bound = min(self.context_length, 4 * wire_bytes + 1024)
        reserve = (prompt_bound * self.prompt_price + self.max_output_tokens * self.completion_price
                   + self.request_price) * Decimal("1.10")
        remaining = min(money(snapshot["remaining_usd"], "remaining limit"), self.run_budget - spent,
                        money(snapshot["limit_usd"], "provider key limit") - self._highwater())
        allowed = reserve <= remaining and remaining > 0
        audit = {**snapshot, "run_spent_observed_usd": str(spent), "reserve_estimate_usd": str(reserve),
                 "allowed": allowed, "reservation_method": "4x UTF-8 bytes plus 1024 tokens; 10% cushion; provider key cap is authoritative"}
        self._state["latest_snapshot"] = snapshot
        self._state["checks"].append(audit)
        atomic_json(self.ledger_path, self._state)
        if not allowed:
            raise BudgetExceeded("budget guard denied request: remaining allowance below conservative reservation")
        return audit

    async def before_call(self, messages, tools):
        return await asyncio.to_thread(self._before_call_sync, messages, tools)

    def protocol_metadata(self):
        return {"provider": "OpenRouter", "base_url": BASE_URL, "model_metadata": self.model_metadata,
                "run_budget_usd": str(self.run_budget), "required_key_cap_usd": str(self.run_budget),
                "provider_key_reset_allowed": False, "platform_experiment": False,
                "budget_policy": {"id": BUDGET_POLICY_ID, "rollback_retry_delays_s": list(ROLLBACK_RETRY_DELAYS_S),
                                  "maximum_additional_key_reads": len(ROLLBACK_RETRY_DELAYS_S),
                                  "monotonic_highwater_required": True, "initial_usage_and_prior_checks_preserved": True,
                                  "persistent_rollback_action": "pause_before_dispatch", "paid_request_retries_added": 0}}

    def finalize(self):
        snapshot = self._key_snapshot()
        spent = self._validate_progress(snapshot, final=True)
        self._state.update(latest_snapshot=snapshot, finished_at=utcnow(), final_observed_spend_usd=str(spent))
        atomic_json(self.ledger_path, self._state)
        return {"execution_environment": ENVIRONMENT, "observed_spend_usd": str(spent),
                "provider_cap_usd": snapshot["limit_usd"]}

    def close(self):
        stream = getattr(self, "_lock_stream", None)
        if stream is not None and not stream.closed:
            stream.close()


async def explore(args, gateway):
    """Five uncached trial-1 runs, explicitly supplementary and post-implementation."""
    from comparison import source_files, stop_for_failure, verify_measurements

    cfg, cases = load_plan(args.settings.resolve(), args.plugins.resolve())
    if len(cases) != 5 or {case["plugin"] for case in cases} != set(TASKS):
        raise ValueError("supplementary exploration requires all five original main-task inputs")
    phase = "supplementary_baseline_post_implementation"
    harness, code_files = source_identity(), source_files()
    protocol = {"schema": "policycheck.supplementary-baseline/v1", "phase": phase,
                "prompt_profile": PROMPT_PROFILE,
                "execution_environment": gateway.execution_environment, "model": gateway.model,
                "settings": cfg["settings"], "trial": 1, "original_harness": harness,
                "config_sha256": hashlib.sha256(args.settings.read_bytes()).hexdigest(),
                "source_files": code_files, "gateway_metadata": gateway.protocol_metadata(),
                "cases": [{key: value for key, value in case.items() if key != "plugin_path"} for case in cases]}
    args.output.mkdir(parents=True, exist_ok=True)
    path = args.output / "protocol.json"
    if path.exists() and read_json(path) != protocol:
        raise ValueError("supplementary source/config protocol changed")
    if not path.exists():
        write_json(path, protocol, gateway.redactor)
    results = []
    complete = {}
    for case in cases:
        destination = args.output / "trial-01" / case["case_id"]
        marker = destination / "supplementary.json"
        if destination.exists() and not marker.exists():
            raise ValueError("partial supplementary request requires inspection before resume")
        if marker.exists():
            result = read_json(marker)
            expected = {"phase": phase, "model": gateway.model, "trial": 1,
                        "execution_environment": gateway.execution_environment,
                        "case_id": case["case_id"], "plugin": case["plugin"], "task": case["task"],
                        "input_sha256": case["input_sha256"],
                        "plugin_source_sha256": case["plugin_source_sha256"],
                        "settings_sha256": digest(cfg["settings"]), "original_harness": harness}
            if any(digest(result.get(key)) != digest(value) for key, value in expected.items()):
                raise ValueError("supplementary resume evidence identity mismatch")
            verify_measurements(result, destination)
            stop_for_failure(result, destination)
            complete[case["case_id"]] = result
    for case in cases:
        destination = args.output / "trial-01" / case["case_id"]
        if case["case_id"] in complete:
            results.append(complete[case["case_id"]])
            continue
        if source_files() != code_files or source_identity() != harness:
            raise ValueError("supplementary source changed during execution")
        try:
            result = await execute_one(case, cfg["settings"], destination, 1, gateway)
            result.update(phase=phase, execution_environment=gateway.execution_environment,
                          supplementary_timing="after implementation; not historical Task 0")
            verify_measurements(result, destination)
            write_json(destination / "result.json", result, gateway.redactor)
            write_json(destination / "supplementary.json", result, gateway.redactor)
        except BaseException as error:
            destination.mkdir(parents=True, exist_ok=True)
            write_json(destination / "controller-error.json", {"phase": phase,
                "time": utcnow(), "error": {"type": type(error).__name__, "message": str(error)},
                "model_calls": None, "incomplete": True}, gateway.redactor)
            raise
        results.append(result)
        write_json(args.output / "batch.json", {"phase": phase, "results": results,
                   "complete": len(results) == 5}, gateway.redactor)
        print(json.dumps({"phase": phase, "case": case["case_id"], "trial": 1,
                          "success": result["success"], "model_calls": result["model_calls"]}))
        stop_for_failure(result, destination)
    write_json(args.output / "batch.json", {"phase": phase, "results": results, "complete": True}, gateway.redactor)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preflight", "explore", "run"])
    parser.add_argument("--key-file", type=Path, default=DEFAULT_KEY)
    parser.add_argument("--dataset", type=Path, default=Path("final/datasets"))
    parser.add_argument("--plugins", type=Path, default=Path("plugins"))
    parser.add_argument("--settings", type=Path, default=Path(__file__).with_name("exploration.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sequence")
    parser.add_argument("--run-budget", default="0.50")
    parser.add_argument("--prior-ledger", type=Path,
                        help="Required for a fresh v3 output; inherit usage/checks from a prior ledger without modifying it")
    args = parser.parse_args()
    settings = read_json(args.settings)["settings"]
    gateway = OpenRouterGateway.from_key_file(args.key_file, args.output / "cost-ledger.json",
        max_output_tokens=settings["max_tokens"], run_budget=args.run_budget, prior_ledger_path=args.prior_ledger)
    failed = False
    try:
        if args.action == "preflight":
            print(json.dumps({"execution_environment": ENVIRONMENT, "model": MODEL,
                              "model_calls_made": 0, **gateway.protocol_metadata()}))
        elif args.action == "explore":
            asyncio.run(explore(args, gateway))
        else:
            from comparison import run
            args.model_slot = "model_2"
            asyncio.run(run(args, gateway=gateway))
    except BaseException:
        failed = True
        raise
    finally:
        try:
            print(json.dumps(gateway.finalize()))
        except Exception as error:
            print(json.dumps({"final_cost_snapshot_error": type(error).__name__,
                              "message": gateway.redactor.text(str(error))}))
            if not failed:
                raise
        finally:
            gateway.close()


if __name__ == "__main__":
    main()
