#!/usr/bin/env python3
"""Build/verify an allowlisted release; never call a model or read private setup.

`plan --profile code` exposes the portable source/fixture set for a fork commit.
`build --profile public` requires complete audited evidence and excludes the
final PDF. The default full build also requires a visually reviewed PDF.
Paths inside every archive preserve final/, plugins/, artifacts/.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
PREFIX = "policycheck-final"
MANIFEST = "BUNDLE-MANIFEST.json"
PLUGINS = ("pc-coverage-timeline", "pc-claim-allocation", "pc-payment-ledger",
           "pc-evidence-audit", "pc-recheck-planner")
RUN_COUNTS = dict(zip(PLUGINS, (3, 3, 4, 4, 5), strict=True))
TOP_FILES = {"README.md", "REPRODUCING.md", "requirements-source.txt", "pyproject.toml", "uv.lock", "Makefile"}
CODE_DIRS = {"experiment", "datasets", "tests", "tools", "docs", "packaging"}
SOURCE_EXTENSIONS = {".py", ".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".toml",
                     ".lock", ".csv", ".sh", ".svg", ".css", ".js"}
REPORT_CODE = {"README.md", "artifact-schema.md", "project.json", "requirements.txt", "test_analysis.py",
               "rubric-audit.md", "runtime-dependency-resolution.json"}
REPORT_OUTPUT = {"Project_Final_Report.pdf", "build-result.json", "visual-review.json"}
PROOF_FILES = {"summary.json", "pytest.xml", "pytest.log", "mutations.json", "source-sha256.json",
               "manifest.json", "ruff.log", "lock-check.log"}
EVIDENCE_ROOTS = {"comparison", "instrumentation-v1", "interruptions", "supplementary", "task0-app", "terminal-setup",
                  "terminal-sessions"}
EVIDENCE_FILES = {
    "accounting-midpoint.json", "accounting-final.json", "independent-audit.json",
    "agent.json", "batch.json", "comparison.json", "consecutive-mcp-check.json", "cost-ledger.json",
    "direct-runtime-preflight.json", "events.jsonl", "failure-trace.json", "hit-verification.json",
    "input.json", "interruption.json", "model-calls.json", "platform-capabilities.json", "prompt.json",
    "protocol.json", "recovery.json", "reproduction-validation.json", "result.json", "runtime-preflight.json",
    "rebuild-runtime-preflight.json", "rebuild-dependency-resolution.json", "rebuild-environment.json",
    "runtime-source-comparison.json", "runtime.log", "session.json", "source-freeze-v2.json", "source-freeze.json",
    "state.json", "summary.csv", "supplementary.json", "verification.json",
}
SESSION_EVIDENCE = re.compile(
    r"session-\d+(?:-(?:final|runtime-preflight|consecutive-mcp-check|rebuild))?\.json"
)
PR_FILES = {"MAPPING.md", "pr-body.md", "validation.json", "validation-tests.log", "validation-lint.log",
            "evaluation-validation.json", "publication.json"}
BLOCKED_PARTS = {
    ".git", ".venv", ".tools", ".upstream", ".codex", ".aws", "private-setup", "dist", "node_modules",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "history", "workspace",
    "verification-workspace", "reference-workspace", "nanoagent-source", "runtime-venv",
}
SENSITIVE_FIELDS = {"api_key", "openai_api_key", "openrouter_api_key", "authorization", "access_token",
                    "refresh_token", "client_secret", "private_key", "password", "rush_attempt_token"}
KEY_PATTERNS = {
    "provider credential": re.compile(rb"\bsk-(?:or-v1-|proj-|ant-)?[A-Za-z0-9_-]{32,}"),
    "GitHub credential": re.compile(rb"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})"),
    "private key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "bearer credential": re.compile(rb"\bBearer\s+[A-Za-z0-9_.~+/=-]{24,}", re.IGNORECASE),
}
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BYTES = 1024 * 1024 * 1024


class PackageError(ValueError):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n").encode()


def safe_relative(value):
    path = PurePosixPath(value)
    if not value or path.is_absolute() or "\\" in value or any(p in {"", ".", ".."} for p in value.split("/")):
        raise PackageError("invalid relative archive path")
    return path


def empty_plugin_env(path):
    return len(path.parts) == 3 and path.parts[:1] == ("plugins",) and path.parts[1] in PLUGINS and path.name == ".env"


def excluded(path):
    return (any(p in BLOCKED_PARTS for p in path.parts)
            or any(p.startswith((".env", ".runtime")) for p in path.parts) and not empty_plugin_env(path)
            or path.name in {".DS_Store", ".lock"}
            or path.name.endswith((".pyc", ".tmp", ".log.lock", ".json.lock")))


def allowed(value, profile="full"):
    if profile not in {"code", "public", "full"}:
        raise PackageError("unknown packaging profile")
    path = safe_relative(value)
    parts = path.parts
    if excluded(path):
        return False
    if parts[0] == "plugins" and len(parts) >= 3 and parts[1] in PLUGINS:
        return (path.suffix in SOURCE_EXTENSIONS or path.name in {"LICENSE", ".gitignore", ".env"}
                or len(parts) == 5 and parts[2] == "src" and parts[3].endswith(".egg-info")
                and path.name == "PKG-INFO")
    if parts[:2] == ("artifacts", "evidence"):
        return (len(parts) == 3 and path.name == "summary.json" or len(parts) == 4 and parts[2] in PLUGINS
                and (path.name in PROOF_FILES or re.fullmatch(r"run-\d+\.json", path.name) is not None))
    if parts[0] != "final" or len(parts) < 2:
        return False
    if len(parts) == 2:
        return path.name in TOP_FILES
    if parts[1] in CODE_DIRS:
        return path.suffix in SOURCE_EXTENSIONS
    if parts[1] == "report":
        return (len(parts) == 3 and path.name in REPORT_CODE
                or profile == "full" and len(parts) == 3 and path.name in REPORT_OUTPUT
                or profile in {"public", "full"} and len(parts) == 4 and parts[2] == "analysis"
                and path.suffix in {".json", ".csv", ".png", ".pdf"})
    if parts[1] == "evidence":
        # These bounded real records are required by the offline audit tests.
        # The complete 210-position primary collection remains release-only.
        code_fixture = (parts[2:4] in {("task0-app", "0.1.0"), ("comparison", "model_2-v2"),
                                      ("interruptions", "rush-session-01")}
                        or value == "final/evidence/comparison/model_1-v2/protocol.json")
        if profile not in {"public", "full"} and not code_fixture:
            return False
        if len(parts) == 4 and re.fullmatch(r"harness-session-\d+", parts[2]):
            # Official raw terminal/event streams are not our redacted task
            # traces; generic key scanning alone is not a reason to publish them.
            return path.name in {"result.json", "accounting.json"}
        return ((len(parts) == 3 or parts[2] in EVIDENCE_ROOTS)
                and (path.name in EVIDENCE_FILES or SESSION_EVIDENCE.fullmatch(path.name) is not None
                     or "_batch_launcher" in parts and re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]+\.json", path.name)))
    if profile not in {"public", "full"}:
        return False
    if parts[1] == "pr":
        # Keep the asset-hash receipt outside the public asset it describes.
        if profile == "public" and path.name == "publication.json":
            return False
        return (len(parts) == 3 and path.name in PR_FILES
                or parts[2:6] == ("staging", "nanoagent", "examples", "verified_history")
                and path.suffix in {".py", ".md", ".sh"})
    return False


def collect_files(root, profile="full"):
    """Never traverse private directories. Reject symlinks before any file read."""
    root = Path(root).absolute()
    selected = []
    starts = [root / "final", root / "artifacts/evidence"] + [root / "plugins" / p for p in PLUGINS]
    for start in starts:
        if not start.exists():
            continue
        if start.is_symlink():
            raise PackageError("symlink source root refused")
        for directory, folders, files in os.walk(start, followlinks=False):
            parent = Path(directory)
            keep = []
            for name in sorted(folders):
                candidate = parent / name
                relative = candidate.relative_to(root)
                if excluded(relative):
                    continue
                # Historical evidence is deliberately not a blanket directory copy.
                if parent == root / "artifacts/evidence" and name not in PLUGINS:
                    continue
                if parent == root / "final" and name not in CODE_DIRS | {"report", "evidence", "pr"}:
                    continue
                if candidate.is_symlink():
                    raise PackageError(f"symlink directory refused: {relative}")
                keep.append(name)
            folders[:] = keep
            for name in sorted(files):
                candidate = parent / name
                relative = candidate.relative_to(root).as_posix()
                if not allowed(relative, profile):
                    continue
                if candidate.is_symlink():
                    raise PackageError(f"symlink file refused: {relative}")
                if empty_plugin_env(PurePosixPath(relative)) and candidate.stat().st_size:
                    raise PackageError(f"nonempty environment file refused without reading: {relative}")
                selected.append(relative)
    return sorted(set(selected))


def scan_public_data(name, data):
    """Only scan already-allowlisted public bytes; errors never echo matches."""
    for label, pattern in KEY_PATTERNS.items():
        if pattern.search(data):
            raise PackageError(f"possible {label} in public file: {name}")

    def inspect(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key.lower() in SENSITIVE_FIELDS and item not in (None, "", "[REDACTED]", "<redacted>"):
                    raise PackageError(f"nonempty sensitive field in public file: {name}")
                inspect(item)
        elif isinstance(value, list):
            for item in value:
                inspect(item)

    try:
        if name.endswith(".json"):
            inspect(json.loads(data))
        elif name.endswith(".jsonl"):
            for line in data.splitlines():
                if line.strip():
                    inspect(json.loads(line))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise PackageError(f"invalid public JSON: {name}") from error
    if name.endswith(".pdf"):
        try:
            from pypdf import PdfReader
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages).encode()
        except Exception as error:
            raise PackageError(f"PDF text could not be checked: {name}") from error
        for label, pattern in KEY_PATTERNS.items():
            if pattern.search(text):
                raise PackageError(f"possible {label} in PDF text: {name}")


def read_public(root, name):
    path = root / name
    if any(parent.is_symlink() for parent in path.parents if parent != root and root in parent.parents):
        raise PackageError(f"public source has a symlink parent: {name}")
    if path.is_symlink() or not path.is_file():
        raise PackageError(f"public source is no longer a regular file: {name}")
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        raise PackageError(f"public source exceeds size limit: {name}")
    if empty_plugin_env(PurePosixPath(name)):
        if size:
            raise PackageError(f"nonempty environment file refused without reading: {name}")
        return b""
    data = path.read_bytes()
    scan_public_data(name, data)
    return data


def required_sources(files):
    required = {f"final/{name}" for name in TOP_FILES}
    required |= {"final/experiment/baseline.py", "final/experiment/comparison.py", "final/experiment/history.py",
                 "final/experiment/openrouter_gateway.py", "final/datasets/manifest.json",
                 "final/datasets/oracle/answers.jsonl", "artifacts/evidence/summary.json"}
    for plugin in PLUGINS:
        required |= {f"plugins/{plugin}/{name}" for name in
                     ("nanoagent.yaml", "contract.py", "pyproject.toml", "uv.lock", ".env")}
        required.add(f"plugins/{plugin}/src/nanoagent_{plugin.replace('-', '_')}.egg-info/PKG-INFO")
        required |= {f"artifacts/evidence/{plugin}/{name}" for name in
                     ("summary.json", "pytest.xml", "pytest.log", "mutations.json", "source-sha256.json")}
        expected = {f"artifacts/evidence/{plugin}/run-{i}.json" for i in range(RUN_COUNTS[plugin])}
        actual = {p for p in files if p.startswith(f"artifacts/evidence/{plugin}/run-") and p.endswith(".json")}
        if actual != expected:
            raise PackageError(f"historical run fixture inventory must be exact: {plugin}")
        required |= expected
        required |= {f"final/evidence/task0-app/0.1.0/{plugin}/{name}" for name in
                     ("input.json", "session.json", "events.jsonl", "verification.json")}
    required |= {"final/evidence/comparison/model_1-v2/protocol.json",
                 "final/evidence/comparison/model_2-v2/protocol.json",
                 "final/evidence/comparison/model_2-v2/cost-ledger.json",
                 "final/evidence/interruptions/rush-session-01/interruption.json"}
    probe_records = [p for p in files if p.startswith("final/evidence/comparison/model_2-v2/")
                     and p.endswith("/comparison.json")]
    if len(probe_records) != 32:
        raise PackageError("real incomplete-probe audit fixtures must contain all 32 recorded requests")
    for record in probe_records:
        required |= {str(PurePosixPath(record).parent / name) for name in
                     ("input.json", "events.jsonl", "model-calls.json", "result.json")}
    missing = sorted(required - set(files))
    if missing:
        raise PackageError("required portable source/fixture missing: " + ", ".join(missing))


def verify_readiness(root, files, *, profile="full"):
    if profile not in {"public", "full"}:
        raise PackageError("release readiness requires the public or full profile")
    required_sources(files)
    selected = set(files)
    required = {"final/report/analysis/analysis.json", "final/evidence/source-freeze-v2.json",
                "final/evidence/interruptions/rush-session-01/recovery.json"}
    if profile == "full":
        required |= {"final/report/Project_Final_Report.pdf", "final/report/build-result.json"}
    if not required <= selected:
        raise PackageError("final report/audit artifacts missing: " + ", ".join(sorted(required - selected)))
    analysis = json.loads(read_public(root, "final/report/analysis/analysis.json"))
    if analysis.get("complete") is not True or analysis.get("missing_requests"):
        raise PackageError("primary analysis is incomplete")
    if not analysis.get("sources"):
        raise PackageError("analysis must identify its actual source files")
    for source in analysis["sources"]:
        name = str(safe_relative(source["path"]))
        if name not in selected:
            raise PackageError(f"analysis source is absent from allowlist: {name}")
        data = read_public(root, name)
        if digest(data) != source["sha256"] or len(data) != source["bytes"]:
            raise PackageError(f"analysis source changed: {name}")
    for figure in analysis.get("figures", []):
        path = Path(figure)
        name = path.relative_to(root).as_posix() if path.is_absolute() else str(safe_relative(figure))
        if name not in selected:
            raise PackageError(f"analysis figure missing from bundle: {name}")
    freeze = json.loads(read_public(root, "final/evidence/source-freeze-v2.json"))
    for name, expected in freeze["source"].items():
        if digest(read_public(root, "final/experiment/" + str(safe_relative(name)))) != expected:
            raise PackageError(f"frozen experimental source changed: {name}")
    if profile == "public":
        if any(f"final/report/{name}" in selected for name in REPORT_OUTPUT):
            raise PackageError("public release must exclude the final PDF and its review/build receipts")
        return
    pdf = read_public(root, "final/report/Project_Final_Report.pdf")
    receipt = json.loads(read_public(root, "final/report/build-result.json"))
    if not pdf.startswith(b"%PDF-") or receipt.get("sha256") != digest(pdf) or receipt.get("bytes") != len(pdf):
        raise PackageError("report receipt does not match PDF bytes")
    reviewed = receipt.get("layout_review") in {"passed", "reviewed", "completed"}
    if not reviewed and "final/report/visual-review.json" in selected:
        review = json.loads(read_public(root, "final/report/visual-review.json"))
        reviewed = review.get("status") == "passed" and review.get("pdf_sha256") == digest(pdf)
    if not reviewed:
        raise PackageError("PDF still needs recorded visual review")


def write_archive(root, files, destination, *, profile="full"):
    """Low-level writer; CLI performs readiness checks before invoking this."""
    root, destination = Path(root).absolute(), Path(destination).absolute()
    if destination.exists():
        raise PackageError("refusing to overwrite an existing archive")
    if len(set(files)) != len(files):
        raise PackageError("duplicate source inventory")
    files = sorted(files)
    records = []
    for name in files:
        if not allowed(name, profile):
            raise PackageError(f"file is outside allowlist: {name}")
        data = read_public(root, name)
        records.append({"path": name, "bytes": len(data), "sha256": digest(data)})
    if sum(r["bytes"] for r in records) > MAX_TOTAL_BYTES:
        raise PackageError("bundle exceeds uncompressed size limit")
    manifest = {"schema": "policycheck.release-bundle/v1", "profile": profile, "files": records,
                "final_report_included": "final/report/Project_Final_Report.pdf" in files,
                "historical_fixture_count": sum("/run-" in r["path"] and r["path"].startswith("artifacts/")
                                                for r in records),
                "excluded": sorted(BLOCKED_PARTS),
                "empty_env_policy": "Only the five original zero-byte plugin .env placeholders are included.",
                "verification_scope": "Integrity and source inventory; actual test status is an external receipt."}
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".bundle-", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    try:
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for row in records + [{"path": MANIFEST}]:
                data = json_bytes(manifest) if row["path"] == MANIFEST else read_public(root, row["path"])
                if "sha256" in row and (digest(data) != row["sha256"] or len(data) != row["bytes"]):
                    raise PackageError(f"source changed during packaging: {row['path']}")
                info = zipfile.ZipInfo(f"{PREFIX}/{row['path']}", date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | (0o755 if row["path"].endswith(".sh") else 0o644)) << 16
                archive.writestr(info, data)
        # Detect source/evidence mutations that occurred after individual writes.
        for row in records:
            if digest(read_public(root, row["path"])) != row["sha256"]:
                raise PackageError(f"source changed during packaging: {row['path']}")
        verify_archive(Path(temporary))
        os.link(temporary, destination)  # Atomic no-overwrite publication on this filesystem.
    finally:
        Path(temporary).unlink(missing_ok=True)
    sha = digest(destination.read_bytes())
    destination.with_suffix(destination.suffix + ".sha256").write_text(f"{sha}  {destination.name}\n")
    return {"archive": str(destination), "sha256": sha, "files": len(records), "bytes": destination.stat().st_size}


def verify_archive(path, *, extract_to=None):
    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        names = [row.filename for row in members]
        if len(set(names)) != len(names) or len(names) > 100000:
            raise PackageError("duplicate/excessive archive member count")
        total = 0
        for row in members:
            name = safe_relative(row.filename)
            if name.parts[0] != PREFIX or len(name.parts) < 2 or row.is_dir():
                raise PackageError("unexpected archive layout")
            if stat.S_ISLNK(row.external_attr >> 16) or row.flag_bits & 1:
                raise PackageError("symlink/encrypted archive entry refused")
            if row.file_size > MAX_FILE_BYTES:
                raise PackageError("archive member exceeds size limit")
            total += row.file_size
        if total > MAX_TOTAL_BYTES:
            raise PackageError("archive exceeds uncompressed size limit")
        if archive.testzip() is not None:
            raise PackageError("archive CRC failed")
        manifest = json.loads(archive.read(f"{PREFIX}/{MANIFEST}"))
        if (manifest.get("schema") != "policycheck.release-bundle/v1"
                or manifest.get("profile") not in {"code", "public", "full"}):
            raise PackageError("unknown archive manifest")
        expected = [f"{PREFIX}/{row['path']}" for row in manifest["files"]] + [f"{PREFIX}/{MANIFEST}"]
        if len(set(expected)) != len(expected) or set(names) != set(expected):
            raise PackageError("archive members do not match manifest")
        for row in manifest["files"]:
            name = row["path"]
            if not allowed(name, manifest["profile"]):
                raise PackageError(f"archive contains disallowed path: {name}")
            data = archive.read(f"{PREFIX}/{name}")
            if len(data) != row["bytes"] or digest(data) != row["sha256"]:
                raise PackageError(f"archive hash/size mismatch: {name}")
            if empty_plugin_env(PurePosixPath(name)) and data:
                raise PackageError("nonempty environment file in archive")
            scan_public_data(name, data)
        if extract_to is not None:
            target = Path(extract_to)
            if not target.is_dir() or any(target.iterdir()):
                raise PackageError("verification extraction requires an existing empty directory")
            for row in members:
                output = target / row.filename
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_bytes(archive.read(row))
                output.chmod((row.external_attr >> 16) & 0o777)
    return {"schema": "policycheck.bundle-verification/v1", "archive_sha256": digest(Path(path).read_bytes()),
            "integrity": "passed", "files": len(manifest["files"]), "uncompressed_bytes": total,
            "profile": manifest["profile"]}


def fresh_tests(archive, python):
    # absolute() deliberately preserves venv/bin/python symlinks and sys.prefix.
    python = Path(python).absolute()
    with tempfile.TemporaryDirectory(prefix="policycheck-release-check-") as directory:
        result = verify_archive(archive, extract_to=directory)
        root = Path(directory) / PREFIX
        required_sources(collect_files(root, result["profile"]))
        env = dict(os.environ)
        env["PATH"] = str(python.parent) + os.pathsep + env.get("PATH", "")
        process = subprocess.run(["make", "-C", "final", "test", f"PYTHON={python}"], cwd=root, env=env,
                                 text=True, capture_output=True, timeout=300, check=False)
        result.update({"fresh_extraction_test": "passed" if process.returncode == 0 else "failed",
                       "test_command": "make -C final test PYTHON=<selected interpreter>",
                       "test_exit_code": process.returncode, "test_stdout": process.stdout,
                       "test_stderr": process.stderr})
        scan_public_data("verification-receipt.json", json_bytes(result))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    plan = commands.add_parser("plan", help="List safe portable files, without reading their content or creating a ZIP")
    plan.add_argument("--profile", choices=("code", "public", "full"), default="full")
    plan.add_argument("--root", type=Path, default=ROOT)
    build = commands.add_parser("build", help="Build a final ZIP only after report readiness gates pass")
    build.add_argument("--root", type=Path, default=ROOT)
    build.add_argument("--profile", choices=("public", "full"), default="full")
    build.add_argument("--name", help="Defaults to Code_Evidence.zip (public) or PolicyCheck_Final_Reproduction.zip (full)")
    verify = commands.add_parser("verify", help="Recheck ZIP, optionally run actual offline tests after fresh extraction")
    verify.add_argument("archive", type=Path)
    verify.add_argument("--test-python", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "plan":
            files = collect_files(args.root, args.profile)
            required_sources(files)
            result = {"profile": args.profile, "files": files, "count": len(files), "historical_run_fixtures": 19}
        elif args.action == "build":
            name = args.name or ("Code_Evidence.zip" if args.profile == "public" else "PolicyCheck_Final_Reproduction.zip")
            if Path(name).name != name or not name.endswith(".zip"):
                raise PackageError("archive name must be a simple .zip filename")
            root = args.root.absolute()
            files = collect_files(root, args.profile)
            verify_readiness(root, files, profile=args.profile)
            result = write_archive(root, files, root / "final/dist" / name, profile=args.profile)
        else:
            result = fresh_tests(args.archive, args.test_python) if args.test_python else verify_archive(args.archive)
            receipt = args.archive.with_suffix(args.archive.suffix + ".verification.json")
            receipt.write_bytes(json_bytes(result))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("test_exit_code", 0) == 0 else 1
    except (PackageError, OSError, zipfile.BadZipFile, json.JSONDecodeError) as error:
        parser.exit(2, f"Package check failed: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
