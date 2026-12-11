"""Two consecutive real MCP/independent-verifier runs with an offline scripted model.

Run in a fresh Python process so MCP's import-time stderr default is not preloaded
by pytest. This is instrumentation validation only, never a real-model experiment.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from final.recovery.v3 import baseline as b  # noqa: E402


async def regression() -> dict:
    from nanoagent.core.agent import Reply, ToolCall
    from nanoagent.runtime.model import Model

    if "mcp.client.stdio" in sys.modules:
        raise AssertionError("regression requires MCP's first import to occur in execute_one")
    cfg, cases = b.load_plan(ROOT / "final/experiment/exploration.json", ROOT / "plugins")
    case = cases[0]

    class ScriptedModel:
        def __init__(self):
            self.calls = 0

        async def query(self, messages, tools, *, on_delta=None):
            self.calls += 1
            if self.calls == 1:
                calls = [ToolCall("resolve", "resolve_coverage", json.dumps(case["arguments"]))]
            elif self.calls == 2:
                observed = next(message for message in reversed(messages) if message["role"] == "tool")
                output = json.loads(observed["content"])
                calls = [ToolCall("submit", "submit", json.dumps(output))]
            else:
                calls = []
            return Reply(content="offline scripted model", tool_calls=calls,
                         usage={"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2})

        async def aclose(self):
            pass

    gateway = b.Gateway("offline-scripted-model", None, 20000, "http://unreachable.invalid/api/v1",
                        "synthetic-offline-token", b.Redactor(("synthetic-offline-token",)),
                        execution_environment="offline_instrumentation_regression",
                        model_identity_source="scripted test stub; no provider request")
    results = []
    with tempfile.TemporaryDirectory(prefix="policycheck-mcp-regression-") as folder:
        # A private installed plugin environment isolates this test from a user's
        # old plugin .venv and never downloads packages. Its source stays identical.
        plugin = Path(folder) / case["plugin"]
        shutil.copytree(case["plugin_path"], plugin,
                        ignore=shutil.ignore_patterns(*b.IGNORED_DIRS, ".DS_Store"))
        if b.tree_digest(plugin) != case["plugin_source_sha256"]:
            raise AssertionError("temporary regression plugin differs from the original source")
        subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(plugin / ".venv")], check=True)
        plugin_python = plugin / ".venv/bin/python"
        purelib = Path(subprocess.check_output([str(plugin_python), "-I", "-c",
                                               "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip())
        # RUSH's dependencies can be split across its export, user install and
        # system site. Reuse the already validated interpreter's complete paths.
        dependencies = [Path(path).resolve() for path in sys.path
                        if path and Path(path).is_dir() and Path(path).resolve() != ROOT]
        linked = list(dict.fromkeys([plugin / "src", *dependencies]))
        (purelib / "regression_dependencies.pth").write_text("".join(str(path) + "\n" for path in linked))
        case = {**case, "plugin_path": plugin}
        with patch.object(Model, "from_config", side_effect=lambda _: ScriptedModel()):
            for trial in (1, 2):
                destination = Path(folder) / f"request-{trial}"
                result = await b.execute_one(case, cfg["settings"], destination, trial, gateway)
                if not result["success"]:
                    trace = destination / "failure-trace.json"
                    detail = trace.read_text() if trace.exists() else json.dumps(result["failure"])
                    detail += "\nRedacted runtime log:\n" + (destination / "runtime.log").read_text()
                    raise AssertionError(f"real MCP regression request {trial} failed: {detail}")
                if result["model_calls"] != 3 or result["verdict"]["valid"] is not True:
                    raise AssertionError("the real original runner did not finish its three scripted turns and verifier")
                events = [json.loads(line) for line in (destination / "events.jsonl").read_text().splitlines()]
                prompt_record = json.loads((destination / "prompt.json").read_text())
                actual_calls = [e["data"] for e in events if e["event"] == "measurement.model.started"]
                assert len(actual_calls) == 3
                assert prompt_record["system"].endswith(b.COMPATIBILITY_SUFFIX)
                assert prompt_record["system"].count(b.COMPATIBILITY_SUFFIX) == 1
                assert all(call["messages"][0]["content"] == prompt_record["system"] for call in actual_calls)
                assert result["prompt_profile"] == b.PROMPT_PROFILE
                tool_events = [event["data"]["name"] for event in events if event["event"] == "task.tool"]
                if "resolve_coverage" not in tool_events or "submit" not in tool_events:
                    raise AssertionError("regression must use both the actual MCP plugin and original submit tool")
                stdio = sys.modules["mcp.client.stdio"]
                if isinstance(inspect.signature(stdio.stdio_client).parameters["errlog"].default, b.SafeLog):
                    raise AssertionError("MCP retained a per-attempt log stream")
                b._check_runtime_log_lifetime()
                results.append({"request": trial, "success": True, "scripted_model_calls": result["model_calls"],
                                "independent_verdict": result["verdict"], "tool_events": tool_events})
    return {"success": True, "real_provider_calls": 0, "consecutive_requests": 2,
            "real_mcp": True, "real_independent_verifier": True, "results": results}


def find_uv(executable: str = sys.executable, root: Path = ROOT) -> str | None:
    # Keep the selected venv path: resolving its Python symlink would look for
    # uv beside the base interpreter and break a portable, separately installed
    # final environment. The pinned final project installs uv in this directory.
    candidates = (Path(executable).absolute().parent / "uv", root / ".tools/runtime/bin/uv")
    return next((str(path) for path in candidates if path.is_file() and os.access(path, os.X_OK)),
                shutil.which("uv"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="policycheck-regression-tools-") as tools:
        real_uv = find_uv()
        if real_uv:
            # The local development environment cannot write the user's global uv
            # cache. Use uv's supported private cache option, keeping MCP and all
            # original plugin commands/checks real. No packages may be downloaded.
            wrapper = Path(tools) / "uv"
            wrapper.write_text("#!/bin/sh\nexport UV_PYTHON=" + shlex.quote(sys.executable)
                               + "\nexport UV_NO_SYNC=1\nexec " + shlex.quote(real_uv)
                               + " --cache-dir " + shlex.quote(str(Path(tools) / "cache"))
                               + ' --offline "$@"\n')
            wrapper.chmod(0o755)
            os.environ["PATH"] = tools + os.pathsep + os.environ.get("PATH", "")
        print(json.dumps(asyncio.run(regression()), indent=2))
