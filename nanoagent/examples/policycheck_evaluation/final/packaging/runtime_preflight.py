"""Offline import/API/source/independent-verifier check for the installed full runtime.

Run with the new interpreter's -I flag. Never loads a credential or constructs a model.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import inspect
import json
import platform
import subprocess
import sys
from dataclasses import fields
from pathlib import Path


def source_files(root: Path) -> dict:
    records = {}
    for file in sorted(root.rglob("*")):
        relative = file.relative_to(root)
        if "__pycache__" in relative.parts or file.suffix in {".pyc", ".pyo"} or file.name == ".DS_Store":
            continue
        if file.is_symlink():
            raise ValueError("runtime source contains symlink")
        if file.is_file():
            data = file.read_bytes()
            records[relative.as_posix()] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    return records


def preflight(source: Path, plugins: Path, config: Path) -> dict:
    import nanoagent
    from nanoagent import helpers
    from nanoagent.core.agent import Agent
    from nanoagent.plugin import load_manifest
    from nanoagent.plugin.tasks import run_task, task_prompt
    from nanoagent.plugin.verifier import verify_input, verify_task
    from nanoagent.runtime.config import ModelConfig
    from nanoagent.runtime.model import Model

    actual = Path(nanoagent.__file__).resolve().parent
    if actual != (source.resolve() / "nanoagent"):
        raise ValueError("import resolved to a different NanoAgent source tree")
    if sys.flags.isolated != 1:
        raise ValueError("preflight must be launched using this venv interpreter with -I")
    # Confirms the *child* interpreter, unaffected by PYTHONPATH, resolves the same source.
    child = json.loads(subprocess.check_output([
        sys.executable, "-I", "-c", "import json,nanoagent; from nanoagent.plugin import load_manifest; "
        "from nanoagent.plugin.verifier import verify_input; "
        "print(json.dumps({'version':nanoagent.__version__,'file':nanoagent.__file__}))"], text=True))
    if Path(child["file"]).resolve().parent != actual:
        raise ValueError("isolated helper child resolves a different NanoAgent source")
    if helpers.command("verifier")[:4] != [sys.executable, "-I", "-m", "nanoagent"]:
        raise ValueError("unexpected verifier helper invocation")
    task_signature = inspect.signature(run_task)
    required = {"make_agent", "make_decider", "timeout", "on_event", "stage"}
    if not required <= set(task_signature.parameters):
        raise ValueError("run_task API is incompatible")
    expected_model_fields = {"model", "provider", "base_url", "api_key", "aws_region", "aws_profile", "temperature",
                             "max_tokens", "request_timeout", "max_retries", "extra_body", "input_price", "output_price"}
    if {field.name for field in fields(ModelConfig)} != expected_model_fields:
        raise ValueError("ModelConfig fields changed; review configuration compatibility")
    inputs = json.loads(config.read_text())
    checks = []
    for entry in inputs["cases"]:
        manifest = load_manifest(plugins / entry["plugin"])
        task = manifest.task(entry["task"])
        arguments = json.loads((config.parent / entry["input"]).read_text())
        if task.runner != "agent" or task.reference is not None or len(task.tools) != 1:
            raise ValueError("expected an original no-reference single-tool main task")
        system, user = task_prompt(manifest, task, arguments)
        verdict = verify_input(manifest, task.tools[0], arguments)
        if verdict.valid is not True or verdict.score != 1:
            raise ValueError("original independent input verifier rejected a prepared input")
        checks.append({"plugin": entry["plugin"], "task": entry["task"], "input_verdict": verdict.to_dict(),
                       "prompt_sha256": hashlib.sha256(json.dumps([system, user]).encode()).hexdigest()})
    files = source_files(actual)
    aggregate = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    dependencies = sorted({(dist.metadata.get("Name", "unknown"), dist.version)
                           for dist in importlib.metadata.distributions()})
    return {"schema": "policycheck.runtime-preflight/v1", "success": True, "model_calls": 0,
            "nanoagent_version": nanoagent.__version__, "runtime_source": str(actual), "source_manifest": files,
            "source_manifest_sha256": aggregate, "python": platform.python_version(), "python_isolated": True,
            "helper_child_matches": True, "helpers_unmodified": "verified command retains -I",
            "signatures": {"Agent": str(inspect.signature(Agent)), "run_task": str(task_signature),
                           "task_prompt": str(inspect.signature(task_prompt)), "Model.query": str(inspect.signature(Model.query)),
                           "verify_task": str(inspect.signature(verify_task))},
            "independent_input_checks": checks, "installed_distributions": [{"name": n, "version": v} for n, v in dependencies]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-site", required=True, type=Path)
    parser.add_argument("--plugins", required=True, type=Path)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("preflight evidence exists; choose a new output path")
    result = preflight(args.source_site, args.plugins, args.config)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({key: result[key] for key in ("success", "model_calls", "nanoagent_version", "source_manifest_sha256")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
