"""Install a private, source-linked experiment CLI into a new isolated venv, offline.

Only approved source/dependency directories are linked; no account settings or
environment credentials are read. The existing NanoAgent source is never changed.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path


def install(venv: Path, source: Path, dependencies: list[Path], experiment: Path) -> dict:
    venv, source, experiment = venv.resolve(), source.resolve(), experiment.resolve()
    dependencies = [path.resolve() for path in dependencies]
    if venv.exists():
        raise ValueError("destination exists; use a new environment and preserve prior evidence")
    for name in ("__init__.py", "__main__.py", "helpers/__init__.py", "helpers/verifier.py",
                 "plugin/__init__.py", "plugin/tasks.py", "plugin/runtime.py", "plugin/verifier.py"):
        if not (source / "nanoagent" / name).is_file():
            raise ValueError(f"full NanoAgent source missing required module: {name}")
    for path in [source, experiment, *dependencies]:
        if not path.is_dir() or "\n" in str(path) or "\r" in str(path):
            raise ValueError("invalid source/dependency/experiment directory")
    for name in ("baseline.py", "comparison.py", "history.py", "exploration.json"):
        if not (experiment / name).is_file():
            raise ValueError(f"experiment source missing: {name}")
    # -I ignores inherited PYTHONPATH/user site; --without-pip performs no download.
    subprocess.run([sys.executable, "-I", "-m", "venv", "--without-pip", str(venv)], check=True)
    python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    purelib = Path(subprocess.check_output(
        [str(python), "-I", "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True).strip())
    # Plain paths in .pth are processed under -I; source precedes the slim official CLI.
    linked = list(dict.fromkeys([source, *dependencies]))
    pth = purelib / "policycheck_source_and_dependencies.pth"
    pth.write_text("".join(str(path) + "\n" for path in linked), encoding="utf-8")
    scripts = {}
    for cli, filename in (("policycheck-baseline", "baseline.py"), ("policycheck-final", "comparison.py")):
        script = python.parent / cli
        script.write_text(
            f"#!{python}\nimport runpy, sys\nsys.path.insert(0, {str(experiment)!r})\n"
            f"runpy.run_path({str(experiment / filename)!r}, run_name='__main__')\n", encoding="utf-8")
        script.chmod(0o755)
        scripts[cli] = str(script)
    record = {"schema": "policycheck.runtime-install/v1", "python": str(python), "linked_paths": [str(p) for p in linked],
              "installation": "fresh venv with plain-path .pth; no NanoAgent source edits", "network_operations": 0,
              "cli": scripts, "installer_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    (venv / "policycheck-install.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--venv", required=True, type=Path)
    parser.add_argument("--source-site", required=True, type=Path)
    parser.add_argument("--dependency-site", action="append", default=[], type=Path)
    parser.add_argument("--experiment", required=True, type=Path)
    args = parser.parse_args()
    result = install(args.venv, args.source_site, args.dependency_site, args.experiment)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
