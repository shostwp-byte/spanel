"""Tests for PR-21: Direct SSH Migration (Host-Key Pinning) & Google Drive Backup Target."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import paramiko
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import deps, migration as migration_api
from app.core.database import get_db
from app.core.secrets import encrypt
from app.models.entities import SftpBackupTarget, User
from app.schemas.schemas import SftpBackupTargetCreate
from app.services import backup_gdrive, backup_remote, ssh_migrate


def test_migration_has_no_auto_add_policy_and_enforces_host_key_pinning():
    src = (REPO_ROOT / "backend" / "app" / "api" / "migration.py").read_text(encoding="utf-8")
    assert "AutoAddPolicy" not in src

    key = paramiko.RSAKey.generate(2048)
    fp = ssh_migrate.compute_host_key_fingerprint(key)
    assert fp.startswith("SHA256:")

    # Exact fingerprint accepted
    policy_ok = ssh_migrate._PinnedHostKeyPolicy(fp)
    policy_ok.missing_host_key(None, "203.0.113.10", key)
    assert policy_ok.observed_fingerprint == fp

    # Tampered / mismatched fingerprint rejected (anti-MITM)
    policy_bad = ssh_migrate._PinnedHostKeyPolicy("SHA256:WrongFingerprintValue1234567890")
    with pytest.raises(ssh_migrate.SshHostKeyMismatch):
        policy_bad.missing_host_key(None, "203.0.113.10", key)

    # Empty fingerprint rejected before any SSH connect
    with pytest.raises(ssh_migrate.SshHostKeyMismatch):
        ssh_migrate.connect_pinned_ssh(
            "203.0.113.10", 22, "root", password="secret", expected_host_key_fingerprint=""
        )


def test_ssh_migration_panel_detection_and_account_parsing(monkeypatch):
    fake_ssh = MagicMock()
    monkeypatch.setattr(ssh_migrate, "_exec_remote", lambda ssh, cmd, timeout=30: (0, "fastpanel\n", ""))
    assert ssh_migrate.detect_remote_panel(fake_ssh) == "fastpanel"

    raw_listing = "alice\texample.com,blog.example.com\t204800\nbob\tshop.vn\t51200\n../evil\tbad.com\t10\n"
    parsed = ssh_migrate.parse_account_listing("fastpanel", raw_listing)
    assert len(parsed) == 2
    assert parsed[0] == {
        "username": "alice",
        "panel_type": "fastpanel",
        "domains": ["example.com", "blog.example.com"],
        "estimated_mb": 200.0,
    }
    assert parsed[1]["username"] == "bob"

    # API RBAC & probe/discover endpoints via TestClient
    admin = User(username="admin", email="admin@example.com", hashed_password="x", role="admin")
    admin.id = 1
    end_user = User(username="u1", email="u1@example.com", hashed_password="x", role="end_user")
    end_user.id = 2

    app = FastAPI()
    app.include_router(migration_api.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[deps.get_current_user] = lambda: end_user
    client = TestClient(app)

    assert client.post("/api/migration/ssh/probe", json={"host": "203.0.113.10", "port": 22}).status_code == 403

    app.dependency_overrides[deps.get_current_user] = lambda: admin
    monkeypatch.setattr(migration_api, "_validate_public_host", lambda h: None)
    monkeypatch.setattr(
        ssh_migrate,
        "probe_ssh_host_key",
        lambda host, port: {"host": host, "port": str(port), "host_key_type": "ssh-ed25519", "host_key_fingerprint": "SHA256:abc123"},
    )
    r_probe = client.post("/api/migration/ssh/probe", json={"host": "203.0.113.10", "port": 22})
    assert r_probe.status_code == 200
    assert r_probe.json()["host_key_fingerprint"] == "SHA256:abc123"


def test_google_drive_backup_target_schema_and_remote_lifecycle(tmp_path, monkeypatch):
    assert SftpBackupTarget.KIND_GDRIVE == "gdrive"
    assert "gdrive" in backup_remote.KINDS

    oauth_json = json.dumps(
        {
            "type": "oauth2",
            "client_id": "cid-123",
            "client_secret": "csec-456",
            "refresh_token": "rtok-789",
        }
    )
    payload = SftpBackupTargetCreate(
        name="Google Drive Primary",
        kind="gdrive",
        bucket="1AbCdEfGhIjKlMnOpQrStUvWxYz",
        secret_key=oauth_json,
        prefix="vps-backups",
    )
    assert payload.kind == "gdrive"
    assert payload.bucket == "1AbCdEfGhIjKlMnOpQrStUvWxYz"

    target = SimpleNamespace(
        name="Google Drive Primary",
        kind="gdrive",
        bucket="1AbCdEfGhIjKlMnOpQrStUvWxYz",
        secret_key=encrypt(oauth_json),
        prefix="",
    )

    calls = []

    def _fake_http(url, *, method="GET", headers=None, data=None, timeout=30):
        calls.append((method, url))
        if "oauth2.googleapis.com/token" in url:
            return 200, {}, json.dumps({"access_token": "tok-xyz"}).encode("utf-8")
        if "uploadType=resumable" in url:
            return 200, {"location": "https://www.googleapis.com/upload/session/123"}, b""
        if "upload/session/123" in url:
            return 200, {}, json.dumps({"id": "fileId12345678", "name": "site.tar.gz", "size": "5"}).encode("utf-8")
        if url.endswith("/files/1AbCdEfGhIjKlMnOpQrStUvWxYz?fields=id%2Cname%2CmimeType&supportsAllDrives=true"):
            return 200, {}, json.dumps({"id": "1AbCdEfGhIjKlMnOpQrStUvWxYz", "name": "Backups", "mimeType": "application/vnd.google-apps.folder"}).encode("utf-8")
        if "/files?" in url and method == "GET":
            return 200, {}, json.dumps({"files": [{"id": "fileId12345678", "name": "site.tar.gz", "size": "5", "modifiedTime": "2026-12-18T00:00:00Z"}]}).encode("utf-8")
        if "alt=media" in url:
            return 200, {}, b"HELLO"
        if method == "DELETE":
            return 204, {}, b""
        raise AssertionError(f"Unexpected HTTP call: {method} {url}")

    import hashlib
    import io

    class _FakeStreamResp(io.BytesIO):
        status = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    hello_meta = json.dumps(
        {"size": "5", "md5Checksum": hashlib.md5(b"HELLO", usedforsecurity=False).hexdigest()}
    ).encode("utf-8")
    monkeypatch.setattr(backup_gdrive, "_http_request", _fake_http)
    monkeypatch.setattr(
        backup_gdrive,
        "_open_google_url",
        lambda url, **kw: (
            _FakeStreamResp(b"HELLO")
            if "alt=media" in url
            else _FakeStreamResp(hello_meta)
            if "fields=size,md5Checksum" in url
            else (_ for _ in ()).throw(AssertionError(url))
        ),
    )

    chk = backup_remote.check(target)
    assert chk["ok"] is True

    local_src = tmp_path / "site.tar.gz"
    local_src.write_bytes(b"HELLO")
    where = backup_remote.upload(target, str(local_src), "site.tar.gz")
    assert where == "Google Drive Primary:fileId12345678"

    listed = backup_remote.list_files(target)
    assert len(listed) == 1
    assert listed[0]["key"] == "fileId12345678"

    dl_dst = tmp_path / "downloaded.tar.gz"
    backup_remote.download(target, "fileId12345678", str(dl_dst))
    assert dl_dst.read_bytes() == b"HELLO"

    backup_remote.delete(target, "fileId12345678")
    assert any(m == "DELETE" and "fileId12345678" in u for m, u in calls)
