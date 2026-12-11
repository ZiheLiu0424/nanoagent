"""Select offline regression tools without depending on an unbundled .tools tree."""

from pathlib import Path

from final.tests import baseline_mcp_regression as regression


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


def test_uv_prefers_python_venv_sibling_without_resolving_symlink(tmp_path, monkeypatch):
    base = executable(tmp_path / "system/bin/python")
    python = tmp_path / "venv/bin/python"
    python.parent.mkdir(parents=True)
    python.symlink_to(base)
    uv = executable(python.parent / "uv")
    executable(tmp_path / ".tools/runtime/bin/uv")
    monkeypatch.setattr(regression.shutil, "which", lambda _: "/path/uv")
    assert Path(regression.find_uv(str(python), tmp_path)) == uv


def test_uv_falls_back_to_legacy_local_tool_then_path(tmp_path, monkeypatch):
    monkeypatch.setattr(regression.shutil, "which", lambda _: "/path/uv")
    local = executable(tmp_path / ".tools/runtime/bin/uv")
    assert regression.find_uv(str(tmp_path / "venv/bin/python"), tmp_path) == str(local)
    local.unlink()
    assert regression.find_uv(str(tmp_path / "venv/bin/python"), tmp_path) == "/path/uv"


def test_nonexecutable_uv_does_not_mask_working_path_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr(regression.shutil, "which", lambda _: "/path/uv")
    uv = executable(tmp_path / "venv/bin/uv")
    uv.chmod(0o644)
    assert regression.find_uv(str(tmp_path / "venv/bin/python"), tmp_path) == "/path/uv"
