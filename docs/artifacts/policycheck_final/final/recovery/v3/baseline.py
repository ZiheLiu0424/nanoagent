"""Measure unmodified NanoAgent main tasks through an existing RUSH terminal gateway.

`plan` is offline and does not inspect environment credentials. Only `run` may call
the model. This client has no result cache, expected-output loader, or fallback model.
"""

from __future__ import annotations

import argparse
import asyncio
import codecs
import contextlib
import hashlib
import inspect
import io
import json
import logging
import math
import os
import re
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

TASKS = {
    "pc-coverage-timeline": "resolve-coverage",
    "pc-claim-allocation": "allocate-claims",
    "pc-payment-ledger": "reconcile-ledger",
    "pc-evidence-audit": "audit-evidence",
    "pc-recheck-planner": "plan-rechecks",
}
USAGE_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens", "reasoning_tokens")
IGNORED_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"}
SCHEMA = "policycheck.baseline-evidence/v1"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def read_json(path: Path) -> Any:
    def reject(value: str) -> None:
        raise ValueError(f"non-finite JSON value: {value}")

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_object, parse_constant=reject)


def canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def tree_digest(root: Path) -> str:
    """Hash source content and relative names, excluding local generated environments."""
    hasher = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in IGNORED_DIRS for part in relative.parts) or path.name == ".DS_Store":
            continue
        if path.is_symlink():
            raise ValueError("source tree contains a symlink")
        if path.is_file():
            name = relative.as_posix().encode()
            data = path.read_bytes()
            hasher.update(len(name).to_bytes(8, "big") + name + len(data).to_bytes(8, "big") + data)
    return hasher.hexdigest()


@dataclass
class Redactor:
    secrets: tuple[str, ...] = field(default=(), repr=False)

    def text(self, value: str) -> str:
        for secret in sorted(set(self.secrets), key=len, reverse=True):
            if secret:
                value = value.replace(secret, "[REDACTED]")
        value = re.sub(r"\bsk-(?:or-v1-|proj-)?[A-Za-z0-9_-]{12,}", "[REDACTED_KEY]", value)
        return re.sub(r"(?i)bearer\s+[A-Za-z0-9._~-]+", "Bearer [REDACTED]", value)

    def clean(self, value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: "[REDACTED]" if str(key).lower() in {
                    "authorization", "api_key", "api-key", "access_token", "refresh_token", "password"
                } else self.clean(item)
                for key, item in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self.clean(item) for item in value]
        return self.text(value) if isinstance(value, str) else value


class SafeLog(io.TextIOBase):
    """Redact complete lines, including secrets split across separate write calls."""

    def __init__(self, stream: Any, redactor: Redactor):
        self.stream, self.redactor, self.pending = stream, redactor, ""
        self._lock = threading.RLock()
        self._pipe: tuple[int, int] | None = None
        self._reader: threading.Thread | None = None
        self._finished = False

    def fileno(self) -> int:
        """MCP passes stderr's fd to its child; redact that stream through an in-memory pipe."""
        with self._lock:
            if self._finished:
                raise ValueError("log is finished")
            if self._pipe is None:
                self._pipe = os.pipe()

                def drain() -> None:
                    decoder = codecs.getincrementaldecoder("utf-8")("replace")
                    try:
                        while True:
                            chunk = os.read(self._pipe[0], 65536)
                            if not chunk:
                                break
                            self.write(decoder.decode(chunk))
                        self.write(decoder.decode(b"", final=True))
                    except OSError:
                        pass

                self._reader = threading.Thread(target=drain, name="redacted-subprocess-log", daemon=True)
                self._reader.start()
            return self._pipe[1]

    def write(self, text: str) -> int:
        with self._lock:
            if self._finished:
                return len(text)
            self.pending += text
            while "\n" in self.pending:
                line, self.pending = self.pending.split("\n", 1)
                self.stream.write(self.redactor.text(line) + "\n")
                self.stream.flush()
        return len(text)

    def flush(self) -> None:
        with self._lock:
            if not self._finished:
                self.stream.flush()

    def finish(self) -> None:
        if self._finished:
            return
        if self._pipe is not None:
            os.close(self._pipe[1])
            self._reader.join(timeout=2)
            os.close(self._pipe[0])
        with self._lock:
            if self._reader is not None and self._reader.is_alive():
                self.stream.write("[log capture ended while a subprocess still held its stream open]\n")
            if self.pending:
                self.stream.write(self.redactor.text(self.pending))
                self.pending = ""
            self.stream.flush()
            self._finished = True


def write_json(path: Path, value: Any, redactor: Redactor) -> None:
    path.write_text(json.dumps(redactor.clean(value), ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def _logging_handlers() -> list[Any]:
    loggers = [logging.getLogger(), *(value for value in logging.Logger.manager.loggerDict.values()
                                     if isinstance(value, logging.Logger))]
    return list({handler for logger in loggers for handler in logger.handlers})


def _check_runtime_log_lifetime() -> None:
    """Fail clearly if a caller reused a process polluted by an older capture implementation."""
    stdio = sys.modules.get("mcp.client.stdio")
    if stdio is not None:
        default = inspect.signature(stdio.stdio_client).parameters["errlog"].default
        if isinstance(default, SafeLog):
            raise RuntimeError("measurement instrumentation retained a per-attempt MCP log; start a fresh process")
    if any(isinstance(getattr(handler, "stream", None), SafeLog) for handler in _logging_handlers()):
        raise RuntimeError("measurement instrumentation retained a per-attempt logging stream; start a fresh process")


@contextlib.contextmanager
def capture_runtime(log: SafeLog):
    """Capture one sequential attempt without binding module defaults to its lifetime.

Runtime imports and model construction must finish before entering. Redirecting the
existing stderr descriptor also captures MCP's stable import-time stderr reference.
"""
    previous_stderr = sys.stderr
    descriptor = saved_descriptor = None
    try:
        try:
            descriptor = previous_stderr.fileno()
        except (AttributeError, OSError, ValueError):
            pass  # e.g. an in-memory stream in a unit test; Python writes remain captured.
        if descriptor is not None:
            previous_stderr.flush()
            saved_descriptor = os.dup(descriptor)
            os.dup2(log.fileno(), descriptor)
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            yield
    finally:
        if saved_descriptor is not None:
            os.dup2(saved_descriptor, descriptor)
            os.close(saved_descriptor)
        # A library may add a handler lazily during execution. Never let it retain
        # this attempt's soon-to-close SafeLog after Python stream restoration.
        for handler in _logging_handlers():
            if getattr(handler, "stream", None) is log:
                handler.setStream(previous_stderr)


@dataclass(frozen=True)
class Gateway:
    model: str
    attempt_id: str | None
    max_output_tokens: int
    base_url: str = field(repr=False)
    key: str = field(repr=False)
    redactor: Redactor = field(repr=False)
    execution_environment: str = "rush_harness_official_gateway"
    model_identity_source: str = "RUSH_REQUEST pinned gateway model; not an independently captured response model field"
    before_call: Any = field(default=None, repr=False)

    @classmethod
    def from_environment(cls, env: dict[str, str] | os._Environ[str] = os.environ) -> Gateway:
        """Only called by explicit run; never logs/serializes gateway addresses or credentials."""
        required = ("RUSH_REQUEST", "RUSH_ATTEMPT_TOKEN", "OPENAI_BASE_URL", "OPENAI_API_KEY", "RUSH_MODEL")
        if any(not env.get(name) for name in required):
            raise ValueError("run requires an active RUSH Harness terminal with its official gateway environment")
        request = read_json(Path(env["RUSH_REQUEST"]))
        if request.get("protocol") != "rush.harness.v1" or request.get("free_form") is not True:
            raise ValueError("baseline exploration requires a free-form rush.harness.v1 terminal session")
        gateway = request.get("openrouter") or {}
        base = env["OPENAI_BASE_URL"].rstrip("/")
        if base != str(gateway.get("base_url", "")).rstrip("/"):
            raise ValueError("gateway environment does not match the RUSH request")
        parsed = urlsplit(base)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("invalid RUSH gateway URL")
        if parsed.query or parsed.fragment or not parsed.path.endswith("/api/v1"):
            raise ValueError("unexpected RUSH gateway path")
        if parsed.hostname in {"openrouter.ai", "api.openai.com"}:
            raise ValueError("direct provider endpoints are not the RUSH attempt gateway")
        if env["OPENAI_API_KEY"] != env["RUSH_ATTEMPT_TOKEN"]:
            raise ValueError("model credential does not match this RUSH process's attempt token")
        if env["RUSH_MODEL"] != gateway.get("model") or "chat_completions" not in gateway.get("dialects", []):
            raise ValueError("model or dialect does not match the RUSH-pinned session")
        if env["RUSH_MODEL"] == "test/model":
            raise ValueError("test/model is not a real-model exploration target")
        maximum = request.get("limits", {}).get("max_output_tokens_per_call")
        if isinstance(maximum, bool) or not isinstance(maximum, int) or maximum < 1:
            raise ValueError("RUSH did not provide a valid output-token limit")
        return cls(
            model=env["RUSH_MODEL"], attempt_id=str(request["attempt_id"]), max_output_tokens=maximum,
            base_url=base, key=env["OPENAI_API_KEY"],
            redactor=Redactor((env["OPENAI_API_KEY"], env["RUSH_ATTEMPT_TOKEN"], base)),
        )


def load_plan(config_file: Path, plugins: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Pure local configuration/input loading; never loads oracle output or credentials."""
    cfg = read_json(config_file)
    expected = {"schema", "trials", "settings", "cases"}
    if not isinstance(cfg, dict) or set(cfg) != expected or cfg["schema"] != "policycheck.exploration/v1":
        raise ValueError("invalid exploration configuration fields/schema")
    if isinstance(cfg["trials"], bool) or not isinstance(cfg["trials"], int) or not 1 <= cfg["trials"] <= 20:
        raise ValueError("trials must be an integer from 1 to 20")
    settings = cfg["settings"]
    keys = {"temperature", "max_tokens", "max_steps", "max_model_calls", "token_limit", "request_timeout_s", "task_timeout_s", "wall_timeout_s"}
    if not isinstance(settings, dict) or set(settings) != keys:
        raise ValueError("settings must declare every measurement setting, with no unknown fields")
    if settings["temperature"] is not None and (
        isinstance(settings["temperature"], bool) or not isinstance(settings["temperature"], (int, float))
        or not math.isfinite(settings["temperature"]) or not 0 <= settings["temperature"] <= 2
    ):
        raise ValueError("temperature must be null or a number from 0 to 2")
    for key in keys - {"temperature"}:
        if isinstance(settings[key], bool) or not isinstance(settings[key], int) or settings[key] <= 0:
            raise ValueError(f"{key} must be a positive integer")
    if not isinstance(cfg["cases"], list) or not cfg["cases"]:
        raise ValueError("cases must be a nonempty list")
    cases = []
    used = set()
    for entry in cfg["cases"]:
        if not isinstance(entry, dict) or set(entry) != {"case_id", "plugin", "task", "input"}:
            raise ValueError("a case contains only case_id, plugin, task, input; expected answers are prohibited")
        plugin, case_id = entry["plugin"], entry["case_id"]
        if plugin not in TASKS or entry["task"] != TASKS[plugin]:
            raise ValueError("case must name one of the five original main agent tasks")
        if not isinstance(case_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", case_id) or case_id in used:
            raise ValueError("case_id must be a unique safe identifier")
        used.add(case_id)
        input_file = config_file.parent / entry["input"]
        arguments = read_json(input_file)
        if not isinstance(arguments, dict):
            raise ValueError("task input must be an object")
        canonical(arguments)
        plugin_path = (plugins / plugin).resolve()
        if not (plugin_path / "nanoagent.yaml").is_file():
            raise ValueError(f"plugin source missing: {plugin}")
        cases.append({**entry, "arguments": arguments, "input_sha256": digest(arguments),
                      "plugin_path": plugin_path, "plugin_source_sha256": tree_digest(plugin_path)})
    return cfg, cases


def totals(calls: list[dict[str, Any]]) -> dict[str, Any]:
    result = {}
    for field_name in USAGE_FIELDS:
        values = [(call.get("usage") or {}).get(field_name) for call in calls]
        known = [value for value in values if isinstance(value, int) and not isinstance(value, bool) and value >= 0]
        missing = len(values) - len(known)
        result[field_name] = {"value": sum(known) if missing == 0 else None, "known_sum": sum(known), "missing_calls": missing}
    return result


class MeasuredModel:
    """Observe the original runtime model; do not change messages, tools, or replies."""

    def __init__(self, original: Any, limit: int, event: Any, before_call: Any = None):
        self.original, self.limit, self.event = original, limit, event
        self.before_call = before_call
        self.calls: list[dict[str, Any]] = []
        self.admission_failure: dict[str, Any] | None = None

    async def query(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, on_delta: Any = None) -> Any:
        if len(self.calls) >= self.limit:
            raise RuntimeError("experiment model-call limit reached")
        if self.before_call is not None:
            check_started = time.perf_counter()
            try:
                admission = self.before_call(messages, tools)
                if inspect.isawaitable(admission):
                    admission = await admission
                self.event("measurement.admission.checked", {"duration_s": time.perf_counter() - check_started,
                                                              "audit": admission})
            except BaseException as error:
                self.admission_failure = {"type": type(error).__name__, "message": str(error)}
                self.event("measurement.admission.rejected", {"duration_s": time.perf_counter() - check_started,
                                                               "error": self.admission_failure})
                raise
        record: dict[str, Any] = {"index": len(self.calls) + 1, "started_at": utcnow(), "usage": None,
                                  "error": None, "request_sha256": digest({"messages": messages, "tools": tools})}
        self.calls.append(record)
        self.event("measurement.model.started", {**record, "messages": messages, "tools": tools})
        started = time.perf_counter()
        try:
            reply = await self.original.query(messages, tools, on_delta=on_delta)
            record["usage"] = dict(reply.usage)
            record["response"] = {"content": reply.content, "tool_calls": [
                {"id": call.id, "name": call.name, "arguments": call.arguments} for call in reply.tool_calls
            ]}
            return reply
        except BaseException as error:
            record["error"] = {"type": type(error).__name__, "message": str(error)}
            raise
        finally:
            record["duration_s"] = time.perf_counter() - started
            record["finished_at"] = utcnow()
            self.event("measurement.model.finished", record)


COMPATIBILITY_SUFFIX = '\n\nExecution requirements: Include every required property in a tool call, including properties whose value is null. Copy the complete structured tool result into submit without omitting fields. If a tool reports an argument error, correct the arguments and call it again. After submit returns Submitted., respond with exactly Done. and make no further tool calls.'
PROMPT_PROFILE = {"id": "gemini-explicit-submission-completion/v1", "suffix": COMPATIBILITY_SUFFIX,
                  "sha256": hashlib.sha256(COMPATIBILITY_SUFFIX.encode()).hexdigest()}

def compatible_prompt(original: str) -> str:
    return original + COMPATIBILITY_SUFFIX


def source_identity() -> dict[str, Any]:
    import nanoagent

    root = Path(nanoagent.__file__).resolve().parent
    paths = ("core/agent.py", "plugin/tasks.py", "plugin/runtime.py", "plugin/verifier.py", "runtime/model.py",
             "runtime/config.py", "inference/providers.py", "inference/backends/sglang.py", "profiler/__init__.py")
    hashes = {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in paths}
    return {"version": nanoagent.__version__, "selected_source_hashes": hashes, "selected_source_sha256": digest(hashes)}


async def execute_one(case: dict[str, Any], settings: dict[str, Any], destination: Path, trial: int, gateway: Gateway) -> dict[str, Any]:
    """One original main-task invocation. Preserve partial evidence on every failure."""
    destination.mkdir(parents=True, exist_ok=False)  # A previous/partial attempt is never silently rerun.
    workspace = destination / "workspace"
    workspace.mkdir()
    redactor = gateway.redactor
    started = time.perf_counter()
    events = (destination / "events.jsonl").open("x", encoding="utf-8")
    summary: dict[str, Any] = {
        "schema": SCHEMA, "phase": "task0", "mode": "nanoagent_shared_compatibility_prompt", "case_id": case["case_id"],
        "plugin": case["plugin"], "task": case["task"], "trial": trial, "started_at": utcnow(),
        "input_sha256": case["input_sha256"], "plugin_source_sha256": case["plugin_source_sha256"],
        "settings": settings, "settings_sha256": digest(settings), "model": gateway.model,
        "model_identity_source": gateway.model_identity_source, "execution_environment": gateway.execution_environment,
        "rush_attempt_id": gateway.attempt_id, "success": False, "failure_stage": None, "failure": None,
        "output": None, "verdict": None, "model_calls": 0, "model_time_s": 0.0,
        "usage": totals([]), "wall_s": None, "runtime_cost_usd": None,
        "cost_note": "Use the RUSH gateway accounting record; this client does not infer provider billing from static prices.",
        "original_harness": None, "client_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
    }
    last_result_at: float | None = None
    last_snapshot: dict[str, Any] | None = None
    measured: MeasuredModel | None = None
    original = None
    stage = "runtime_import"

    def event(kind: str, data: Any) -> None:
        nonlocal last_result_at
        elapsed = time.perf_counter() - started
        if kind == "task.result":
            last_result_at = elapsed
            summary["output"] = data["response"]
        elif kind == "task.verdict":
            summary["verdict"] = data
            summary["final_verification_observed_s"] = None if last_result_at is None else elapsed - last_result_at
        # Reasoning text is unnecessary for token/latency verification; usage still includes it.
        if kind == "task.delta" and data.get("kind") == "reasoning":
            return
        record = redactor.clean({"time": utcnow(), "elapsed_s": elapsed, "event": kind, "data": data})
        events.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
        events.flush()

    write_json(destination / "input.json", case["arguments"], redactor)
    write_json(destination / "state.json", {"status": "started", **summary}, redactor)
    with (destination / "runtime.log").open("x", encoding="utf-8") as raw_log:
        safe_log = SafeLog(raw_log, redactor)
        try:
            from nanoagent.core.agent import Agent
            from nanoagent.plugin import load_manifest
            from nanoagent.plugin.tasks import run_task, task_prompt
            from nanoagent.runtime.config import ModelConfig
            from nanoagent.runtime.model import Model

            class ObservedAgent(Agent):
                async def run(self, *args: Any, **kwargs: Any) -> Any:
                    nonlocal last_snapshot
                    prior = kwargs.get("on_step")

                    def step(result: Any) -> None:
                        nonlocal last_snapshot
                        last_snapshot = {"answer": result.answer, "messages": result.messages, "tool_calls": result.tool_calls,
                                         "stop_reason": str(result.stop_reason), "steps": result.steps, "error": result.error,
                                         "profile": None if result.profile is None else result.profile.to_dict()}
                        if prior:
                            prior(result)

                    kwargs["on_step"] = step
                    return await super().run(*args, **kwargs)

            _check_runtime_log_lifetime()
            summary["original_harness"] = source_identity()
            stage = "setup"
            manifest = load_manifest(case["plugin_path"])
            task = manifest.task(case["task"])
            if task.runner != "agent" or task.reference is not None:
                raise ValueError("exploration requires the original no-reference main agent task")
            if tree_digest(case["plugin_path"]) != case["plugin_source_sha256"]:
                raise ValueError("plugin source changed after plan loading")
            if settings["max_tokens"] > gateway.max_output_tokens:
                raise ValueError("configured output cap exceeds the RUSH session cap")
            system, user = task_prompt(manifest, task, case["arguments"])
            system = compatible_prompt(system)
            summary["prompt_profile"] = PROMPT_PROFILE
            write_json(destination / "prompt.json", {"system": system, "user": user}, redactor)
            model_cfg = ModelConfig(
                model=gateway.model, provider="openrouter", base_url=gateway.base_url, api_key=gateway.key,
                aws_region=None, aws_profile=None, temperature=settings["temperature"], max_tokens=settings["max_tokens"],
                request_timeout=float(settings["request_timeout_s"]), max_retries=0, extra_body=[],
                input_price=0.0, output_price=0.0,
            )
            original = Model.from_config(model_cfg)
            measured = MeasuredModel(original, settings["max_model_calls"], event, gateway.before_call)

            def make_agent(prompt: str) -> Agent:
                return ObservedAgent(measured, [], system_prompt=compatible_prompt(prompt), max_steps=settings["max_steps"],
                                     cost_limit=None, token_limit=settings["token_limit"], context_window=None,
                                     compact=False, hooks=None)

            with capture_runtime(safe_log):
                stage = "task_execution"
                outcome = await asyncio.wait_for(run_task(
                    manifest, task, case["arguments"], workspace, make_agent=make_agent, make_decider=None,
                    timeout=float(settings["task_timeout_s"]), on_event=event,
                    stage=lambda folder: folder.mkdir(parents=True, exist_ok=True),
                ), timeout=settings["wall_timeout_s"])
                summary["output"] = outcome.output
                summary["verdict"] = outcome.verdict.to_dict()
                summary["success"] = outcome.verdict.valid is True
                if not summary["success"]:
                    summary["failure_stage"] = "verifier_rejection"
                    summary["failure"] = {"type": "InvalidVerdict", "message": outcome.verdict.message}
        except BaseException as error:
            summary["failure_stage"] = stage
            summary["failure"] = {"type": type(error).__name__, "message": str(error)}
            # Python's normal traceback includes source locations, never frame locals/env.
            write_json(destination / "failure-trace.json", {"traceback": traceback.format_exc()}, redactor)
            if measured and measured.admission_failure is not None:
                summary["failure_stage"] = "model_admission"
                summary["admission_failure"] = True
                summary["failure"] = measured.admission_failure
            elif type(error).__name__ in {"TaskNotSubmitted"} or "without calling submit" in str(error):
                summary["failure_stage"] = "missing_submission"
            elif isinstance(error, (asyncio.TimeoutError, TimeoutError)):
                summary["failure_stage"] = "timeout"
            elif measured and measured.calls and measured.calls[-1].get("error"):
                summary["failure_stage"] = "model_request"
            elif summary["output"] is not None and summary["verdict"] is None:
                summary["failure_stage"] = "verification_error"
            event("measurement.failure", summary["failure"])
        finally:
            if original is not None:
                try:
                    with capture_runtime(safe_log):
                        await original.aclose()
                except Exception as error:
                    event("measurement.cleanup_error", {"type": type(error).__name__, "message": str(error)})
            safe_log.finish()
    summary["wall_s"] = time.perf_counter() - started
    calls = [] if measured is None else measured.calls
    summary.update({"finished_at": utcnow(), "model_calls": len(calls),
                    "model_time_s": sum(call["duration_s"] for call in calls), "usage": totals(calls)})
    if summary["success"] and not calls:
        summary.update({"success": False, "failure_stage": "measurement_validation",
                        "failure": {"type": "NoModelCalls", "message": "an agent exploration requires actual model calls"}})
    write_json(destination / "model-calls.json", calls, redactor)
    write_json(destination / "agent.json", last_snapshot, redactor)
    write_json(destination / "result.json", summary, redactor)
    write_json(destination / "state.json", {"status": "finished", "success": summary["success"],
                                          "finished_at": summary["finished_at"]}, redactor)
    events.close()
    return redactor.clean(summary)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "run"))
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("exploration.json"))
    parser.add_argument("--plugins", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", choices=tuple(TASKS))
    parser.add_argument("--all", action="store_true", help="explicitly select all five tasks")
    parser.add_argument("--trial", type=int, help="one configured trial, 1-based")
    args = parser.parse_args(argv)
    cfg, cases = load_plan(args.config.resolve(), args.plugins.resolve())
    if args.case:
        cases = [case for case in cases if case["plugin"] == args.case]
    trials = [args.trial] if args.trial else list(range(1, cfg["trials"] + 1))
    if any(trial not in range(1, cfg["trials"] + 1) for trial in trials):
        parser.error("trial is outside the configured trial range")
    public = {"schema": cfg["schema"], "settings": cfg["settings"], "trials": trials,
              "cases": [{key: value for key, value in case.items() if key != "plugin_path"} for case in cases],
              "planned_task_invocations": len(cases) * len(trials), "model_calls_made": 0}
    if args.action == "plan":
        print(json.dumps(public, ensure_ascii=False, indent=2))
        return 0
    if not args.output or bool(args.case) == bool(args.all):
        parser.error("run requires --output and exactly one of --case/--all")
    gateway = Gateway.from_environment()
    # Never enable SDK wire/debug logs; the client records only its explicit safe event schema.
    for name in ("openai", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    args.output.mkdir(parents=True, exist_ok=True)
    results = []
    for trial in trials:
        for case in cases:
            destination = args.output / f"trial-{trial:02d}" / case["case_id"]
            if destination.exists():
                raise FileExistsError(f"existing attempt preserved; choose a new output location: {destination}")
            result = asyncio.run(execute_one(case, cfg["settings"], destination, trial, gateway))
            results.append(result)
            print(json.dumps({"case": case["case_id"], "trial": trial, "success": result["success"],
                              "model_calls": result["model_calls"], "wall_s": result["wall_s"],
                              "failure_stage": result["failure_stage"]}))
            if result["failure_stage"] in {"runtime_import", "setup", "model_request", "model_admission"}:
                write_json(args.output / "batch.json", {"results": results, "stopped_early": True}, gateway.redactor)
                return 1
    write_json(args.output / "batch.json", {"results": results, "stopped_early": False}, gateway.redactor)
    return 0 if all(result["success"] for result in results) else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, FileExistsError) as error:
        # Deliberately no raw traceback/config/environment dump at the command boundary.
        print(f"baseline: {Redactor().text(str(error))}", file=sys.stderr)
        raise SystemExit(2) from None
