"""环境自检单测（T1-4）：tempdir 探测三态 + /api/health 暴露字段。"""
from __future__ import annotations

from app.envcheck import tempdir_ok


def test_tempdir_ok_writable_in_normal_env():
    out = tempdir_ok()
    assert out["writable"] is True
    assert out["path"] != ""
    assert isinstance(out["fell_back_to_cwd"], bool)


def test_tempdir_reports_unwritable(monkeypatch):
    import tempfile
    missing = "Z:/__meridian_no_such_dir__"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: missing)
    out = tempdir_ok()
    assert out["writable"] is False
    assert out.get("error", "") != ""


def test_tempdir_flags_cwd_fallback(monkeypatch, tmp_path):
    import tempfile
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.chdir(tmp_path)
    out = tempdir_ok()
    assert out["writable"] is True
    assert out["fell_back_to_cwd"] is True


def test_health_endpoint_exposes_tempdir():
    from fastapi.testclient import TestClient

    from app.main import app
    with TestClient(app) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert "tempdir" in body
        assert body["tempdir"]["writable"] is True
