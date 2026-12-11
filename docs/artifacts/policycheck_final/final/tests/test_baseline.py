"""Offline measurement-client tests. No provider call or official attempt is made."""

import asyncio
import builtins
import io
import json
import logging
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from final.experiment import baseline as b

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "final/experiment/exploration.json"
PLUGINS = ROOT / "plugins"


def test_plan_is_offline_and_uses_only_main_inputs(monkeypatch, capsys):
    monkeypatch.setattr(b.Gateway, "from_environment", lambda: pytest.fail("plan must not inspect credentials"))
    assert b.main(["plan", "--plugins", str(PLUGINS), "--trial", "1"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["model_calls_made"] == 0
    assert plan["planned_task_invocations"] == 5
    assert {case["task"] for case in plan["cases"]} == set(b.TASKS.values())
    assert all("expected" not in case and "expected" not in case["arguments"] for case in plan["cases"])


@pytest.mark.parametrize("text", ['{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}'])
def test_ambiguous_json_is_rejected(tmp_path, text):
    path = tmp_path / "input.json"
    path.write_text(text)
    with pytest.raises(ValueError):
        b.read_json(path)


def test_missing_cached_usage_is_not_zero():
    aggregate = b.totals([{"usage": {"prompt_tokens": 10, "cached_tokens": 7}}, {"usage": {"prompt_tokens": 20}}])
    assert aggregate["prompt_tokens"] == {"value": 30, "known_sum": 30, "missing_calls": 0}
    assert aggregate["cached_tokens"] == {"value": None, "known_sum": 7, "missing_calls": 1}
    assert b.totals([])["cached_tokens"]["value"] == 0


def test_secret_redaction_across_partial_writes():
    output = io.StringIO()
    redactor = b.Redactor(("example-attempt-token", "http://internal.invalid/api/v1"))
    log = b.SafeLog(output, redactor)
    log.write("key=example-attempt-")
    log.flush()
    assert output.getvalue() == ""
    log.write("token at http://internal.invalid/api/v1\n")
    log.write("Authorization: Bearer private-value")
    log.finish()
    assert "example-attempt" not in output.getvalue()
    assert "internal.invalid" not in output.getvalue()
    assert "private-value" not in output.getvalue()
    assert redactor.clean({"api_key": "anything", "nested": {"text": "example-attempt-token"}}) == {
        "api_key": "[REDACTED]", "nested": {"text": "[REDACTED]"}
    }


def test_subprocess_stderr_fileno_is_captured_and_redacted():
    output = io.StringIO()
    log = b.SafeLog(output, b.Redactor(("synthetic-child-secret",)))
    subprocess.run([sys.executable, "-I", "-c",
                    "import os; os.write(2,b'synthetic-child-'); os.write(2,b'secret\\nordinary line\\n')"],
                   stderr=log, check=True)
    log.finish()
    assert output.getvalue() == "[REDACTED]\nordinary line\n"


def test_capture_restores_lazily_created_logging_handler():
    output = io.StringIO()
    log = b.SafeLog(output, b.Redactor(("synthetic-handler-token",)))
    logger = logging.getLogger("policycheck-test-lazy-handler")
    previous_stderr = sys.stderr
    handler = None
    try:
        with b.capture_runtime(log):
            handler = logging.StreamHandler()
            logger.addHandler(handler)
            logger.warning("synthetic-handler-token")
        assert handler.stream is previous_stderr
        log.finish()
        assert "synthetic-handler-token" not in output.getvalue()
        b._check_runtime_log_lifetime()
    finally:
        if handler is not None:
            logger.removeHandler(handler)


def test_two_consecutive_real_mcp_tasks_in_fresh_process():
    result = subprocess.run([sys.executable, "-I", str(Path(__file__).with_name("baseline_mcp_regression.py"))],
                            text=True, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stdout + result.stderr
    evidence = json.loads(result.stdout)
    assert evidence["success"] and evidence["consecutive_requests"] == 2
    assert evidence["real_mcp"] and evidence["real_independent_verifier"]
    assert evidence["real_provider_calls"] == 0


def fake_environment(tmp_path):
    request = {
        "protocol": "rush.harness.v1", "free_form": True, "attempt_id": "offline-test",
        "openrouter": {"base_url": "http://gateway.invalid/api/v1", "model": "deepseek/example",
                       "dialects": ["chat_completions"]},
        "limits": {"max_output_tokens_per_call": 20000},
    }
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request))
    return {"RUSH_REQUEST": str(path), "RUSH_ATTEMPT_TOKEN": "synthetic-token",
            "OPENAI_BASE_URL": request["openrouter"]["base_url"], "OPENAI_API_KEY": "synthetic-token",
            "RUSH_MODEL": "deepseek/example"}


@pytest.mark.parametrize("field,value", [("RUSH_MODEL", "different/model"), ("OPENAI_API_KEY", "different-token"),
                                         ("OPENAI_BASE_URL", "https://openrouter.ai/api/v1")])
def test_gateway_rejects_environment_drift(tmp_path, field, value):
    env = fake_environment(tmp_path)
    env[field] = value
    with pytest.raises(ValueError):
        b.Gateway.from_environment(env)


def test_gateway_repr_has_no_secret(tmp_path):
    gateway = b.Gateway.from_environment(fake_environment(tmp_path))
    assert "synthetic-token" not in repr(gateway)
    assert "gateway.invalid" not in repr(gateway)


def test_measured_model_preserves_request_and_partial_failure():
    messages, tools = [{"role": "user", "content": "actual input"}], []
    seen = []

    class Model:
        async def query(self, actual_messages, actual_tools, *, on_delta):
            assert actual_messages is messages and actual_tools is tools
            raise TimeoutError("synthetic interrupted response")

    measured = b.MeasuredModel(Model(), 1, lambda kind, data: seen.append(kind))
    with pytest.raises(TimeoutError):
        asyncio.run(measured.query(messages, tools))
    assert measured.calls[0]["usage"] is None
    assert measured.calls[0]["error"]["type"] == "TimeoutError"
    assert measured.calls[0]["duration_s"] >= 0
    with pytest.raises(RuntimeError, match="limit"):
        asyncio.run(measured.query(messages, tools))
    assert len(measured.calls) == 1
    assert seen == ["measurement.model.started", "measurement.model.finished"]


def test_admission_rejection_is_not_a_model_call():
    seen = []

    class Model:
        async def query(self, *args, **kwargs):
            pytest.fail("a rejected admission must not dispatch")

    async def check(messages, tools):
        raise RuntimeError("budget guard rejected synthetic request")

    measured = b.MeasuredModel(Model(), 2, lambda kind, data: seen.append(kind), check)
    with pytest.raises(RuntimeError, match="budget"):
        asyncio.run(measured.query([], []))
    assert measured.calls == []
    assert measured.admission_failure["type"] == "RuntimeError"
    assert seen == ["measurement.admission.rejected"]


@pytest.mark.parametrize("fail", [False, True])
def test_execution_writes_actual_result_or_failure_without_credentials(tmp_path, monkeypatch, fail):
    from nanoagent.core.agent import Reply
    from nanoagent.plugin import tasks
    from nanoagent.plugin.verifier import Verification
    from nanoagent.runtime.model import Model

    cfg, cases = b.load_plan(CONFIG, PLUGINS)
    gateway = b.Gateway.from_environment(fake_environment(tmp_path))
    model = SimpleNamespace(closed=False)

    async def query(messages, tools, *, on_delta):
        print("synthetic-token")
        if fail:
            raise RuntimeError("synthetic-token upstream failure")
        return Reply(content="actual synthetic response", usage={"prompt_tokens": 11, "completion_tokens": 3})

    async def close():
        model.closed = True

    model.query, model.aclose = query, close
    monkeypatch.setattr(Model, "from_config", lambda config: model)

    async def run_task(manifest, task, arguments, workspace, *, make_agent, on_event, **kwargs):
        agent = make_agent("original task prompt")
        await agent.run("actual task input")
        output = {"synthetic_output": "observed, not expected"}
        verdict = Verification(True, 1.0, "offline fixture only", {})
        on_event("task.result", {"response": output})
        on_event("task.verdict", verdict.to_dict())
        return SimpleNamespace(output=output, verdict=verdict)

    monkeypatch.setattr(tasks, "run_task", run_task)
    destination = tmp_path / "evidence"
    result = asyncio.run(b.execute_one(cases[0], cfg["settings"], destination, 1, gateway))
    assert model.closed
    assert result["model_calls"] == 1
    assert result["success"] is (not fail)
    assert result["wall_s"] >= result["model_time_s"] >= 0
    assert result["usage"]["cached_tokens"]["value"] is None
    if fail:
        assert result["failure_stage"] == "model_request"
        assert result["output"] is None
    else:
        assert result["output"] == {"synthetic_output": "observed, not expected"}
        assert result["usage"]["prompt_tokens"]["value"] == 11
    for path in destination.iterdir():
        if path.is_file():
            assert "synthetic-token" not in path.read_text()
    assert json.loads((destination / "state.json").read_text())["status"] == "finished"
    with pytest.raises(FileExistsError):
        asyncio.run(b.execute_one(cases[0], cfg["settings"], destination, 1, gateway))


def test_missing_plugin_runtime_is_a_zero_call_recorded_failure(tmp_path, monkeypatch):
    cfg, cases = b.load_plan(CONFIG, PLUGINS)
    gateway = b.Gateway.from_environment(fake_environment(tmp_path))
    original_import = builtins.__import__

    def unavailable(name, *args, **kwargs):
        if name == "nanoagent.plugin":
            raise ImportError("synthetic-token plugin runtime missing from slim CLI export")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", unavailable)
    destination = tmp_path / "early-failure"
    result = asyncio.run(b.execute_one(cases[0], cfg["settings"], destination, 1, gateway))
    assert result["failure_stage"] == "runtime_import"
    assert result["failure"]["type"] == "ImportError"
    assert result["model_calls"] == 0
    assert result["usage"]["prompt_tokens"]["value"] == 0
    assert result["original_harness"] is None
    assert result["output"] is None and result["verdict"] is None
    assert result["wall_s"] >= 0
    assert json.loads((destination / "model-calls.json").read_text()) == []
    assert json.loads((destination / "state.json").read_text())["status"] == "finished"
    assert "synthetic-token" not in (destination / "result.json").read_text()


def test_admission_failure_is_recorded_without_dispatch(tmp_path, monkeypatch):
    from dataclasses import replace

    from nanoagent.plugin import tasks
    from nanoagent.runtime.model import Model

    cfg, cases = b.load_plan(CONFIG, PLUGINS)

    async def reject(messages, tools):
        raise RuntimeError("budget guard: synthetic-token unavailable")

    async def query(*args, **kwargs):
        pytest.fail("budget rejection must happen before a model query")

    async def close():
        pass

    async def run_task(*args, make_agent, **kwargs):
        await make_agent("original task prompt").run("actual task input")
        pytest.fail("rejected query must fail execution")

    gateway = replace(b.Gateway.from_environment(fake_environment(tmp_path)), before_call=reject,
                      execution_environment="independent_openrouter", attempt_id=None,
                      model_identity_source="configured direct provider model")
    monkeypatch.setattr(Model, "from_config", lambda config: SimpleNamespace(query=query, aclose=close))
    monkeypatch.setattr(tasks, "run_task", run_task)
    result = asyncio.run(b.execute_one(cases[0], cfg["settings"], tmp_path / "rejected", 1, gateway))
    assert result["failure_stage"] == "model_admission"
    assert result["admission_failure"] is True
    assert result["model_calls"] == 0
    assert result["rush_attempt_id"] is None
    assert result["execution_environment"] == "independent_openrouter"
    assert result["model_identity_source"] == "configured direct provider model"
