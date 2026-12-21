"""Round 26 Audit Remediation tests for PR-C:
- X9: Google Drive SSRF via token_uri, host allowlist, redirect blocking, and error body sanitization
- X13: Google Drive streaming download (chunked to disk, never full-buffer resp.read())
- Y9: Google Drive resumable upload Range header parsing, incomplete 308 rejection, 5xx retry
- Y10: Google Drive list_files pagination, no folder creation on list, backslash+quote escaping
- X12: Google Drive wired in backup_scheduler and restore_sources (list_source, push, fetch)
- X10/X11/Y12/Y13/Y14: SSH migration anchored globs, mktemp -d, unsupported panel rejection,
  no silent local overwrite, disk space check, and ssh-rsa disabled_algorithms
"""

from __future__ import annotations

import io
import json
import stat as _stat
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import Base
from app.core.secrets import encrypt
from app.models.entities import BackupSchedule, SftpBackupTarget
from app.services import backup, backup_gdrive, backup_scheduler, restore_sources, ssh_migrate


def _make_db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(autocommit=False, autoflush=False, bind=engine)()


def _gdrive_oauth_target(extra_creds: dict | None = None, *, bucket: str = "1AbCdEfGhIjKlMnOpQrStUvWxYz", prefix: str = ""):
    creds = {
        "type": "oauth2",
        "client_id": "cid-1",
        "client_secret": "csec-1",
        "refresh_token": "rtok-1",
    }
    if extra_creds:
        creds.update(extra_creds)
    return SimpleNamespace(
        id=1,
        name="GDrive Primary",
        kind="gdrive",
        bucket=bucket,
        prefix=prefix,
        secret_key=encrypt(json.dumps(creds)),
        is_active=True,
    )


def test_x9_gdrive_ignores_user_token_uri_blocks_non_google_hosts_and_redirects(monkeypatch):
    # Attacker supplies AWS IMDS / internal token_uri inside credentials JSON
    evil_target = _gdrive_oauth_target({"token_uri": "https://169.254.169.254/latest/meta-data/"})
    seen_urls: list[str] = []

    def _capture_http(url, *, method="GET", headers=None, data=None, timeout=30):
        seen_urls.append(url)
        return 200, {}, json.dumps({"access_token": "good-tok"}).encode("utf-8")

    monkeypatch.setattr(backup_gdrive, "_http_request", _capture_http)
    tok = backup_gdrive.get_access_token(evil_target)
    assert tok == "good-tok"
    assert seen_urls == [backup_gdrive.GOOGLE_TOKEN_URI]
    assert "169.254.169.254" not in seen_urls[0]

    # Direct host allowlist rejects internal/attacker URLs and non-HTTPS schemes
    for bad_url in (
        "http://www.googleapis.com/drive/v3/files",
        "https://169.254.169.254/latest/meta-data/",
        "https://evil.example.com/oauth2/token",
        "https://oauth2.googleapis.com.evil.com/token",
        "https://user:pass@www.googleapis.com/drive/v3/files",
        "https://www.googleapis.com:8443/drive/v3/files",
    ):
        with pytest.raises(backup_gdrive.GoogleDriveError):
            backup_gdrive._validate_google_url(bad_url)

    # _NoRedirectHandler rejects 301/302/303/307 and 308 with Location
    handler = backup_gdrive._NoRedirectHandler()
    dummy_req = SimpleNamespace(full_url="https://www.googleapis.com/drive/v3/files")
    for code in (301, 302, 303, 307):
        with pytest.raises(backup_gdrive.GoogleDriveError, match="disallowed HTTP redirect"):
            getattr(handler, f"http_error_{code}")(dummy_req, None, code, "Moved", {"Location": "http://127.0.0.1/"})
    with pytest.raises(backup_gdrive.GoogleDriveError, match="disallowed HTTP redirect"):
        handler.http_error_308(dummy_req, None, 308, "Permanent Redirect", {"Location": "http://127.0.0.1/"})

    # 308 without Location (Google resumable upload) passes through as HTTPError(308)
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        handler.http_error_308(dummy_req, io.BytesIO(b""), 308, "Resume Incomplete", {"Range": "bytes=0-1023"})
    assert exc_info.value.code == 308

    # Raw HTML / internal secret body is never reflected by _sanitize_error_detail
    raw_secret = b"<html><body>AWS_SECRET_ACCESS_KEY=supersecret123</body></html>"
    sanitized = backup_gdrive._sanitize_error_detail(500, raw_secret)
    assert sanitized == "HTTP 500"
    assert "supersecret123" not in sanitized


def test_x13_y9_y10_gdrive_streaming_download_resumable_range_and_pagination(tmp_path, monkeypatch):
    target = _gdrive_oauth_target(prefix="srv1")

    # X13: Streaming download must read chunks iteratively, never single full resp.read()
    chunk_calls: list[int] = []

    class _ChunkedStream:
        def __init__(self, payload: bytes):
            self._bio = io.BytesIO(payload)

        def read(self, size=-1):
            chunk_calls.append(size)
            assert size > 0, "download() must stream with bounded chunk size, not unbounded read()"
            return self._bio.read(size)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(backup_gdrive, "get_access_token", lambda t: "tok")
    payload_bytes = b"A" * (backup_gdrive.DOWNLOAD_CHUNK_SIZE + 512)
    monkeypatch.setattr(backup_gdrive, "_open_google_url", lambda url, **kw: _ChunkedStream(payload_bytes))

    out_file = tmp_path / "streamed.tar.gz"
    backup_gdrive.download(target, "fileId12345678", str(out_file))
    assert out_file.read_bytes() == payload_bytes
    assert len(chunk_calls) >= 2

    # Y9: Resumable upload honors 308 Range header, retries transient 503, and fails if final status is 308
    local_bin = tmp_path / "user-alice-2026-12-21.tar.gz"
    local_bin.write_bytes(b"0123456789ABCDEF")
    monkeypatch.setattr(backup_gdrive, "CHUNK_SIZE", 8)
    monkeypatch.setattr(backup_gdrive.time, "sleep", lambda s: None)

    put_ranges: list[str] = []
    state = {"attempt": 0}

    def _fake_upload_http(url, *, method="GET", headers=None, data=None, timeout=30):
        if "mimeType = 'application/vnd.google-apps.folder'" in url or "mimeType+%3D+%27application%2Fvnd.google-apps.folder%27" in url:
            return 200, {}, json.dumps({"files": [{"id": "subFolder12345"}]}).encode()
        if "uploadType=resumable" in url:
            return 200, {"location": "https://www.googleapis.com/upload/session/abc"}, b""
        if "upload/session/abc" in url:
            put_ranges.append((headers or {}).get("Content-Range", ""))
            state["attempt"] += 1
            if state["attempt"] == 1:
                # Server only committed first 4 bytes (0-3) despite 8 bytes sent!
                return 308, {"range": "bytes=0-3"}, b""
            if state["attempt"] == 2:
                # Transient 503 on second chunk -> must retry!
                raise backup_gdrive.GoogleDriveError("Google Drive API error (HTTP 503)")
            if state["attempt"] == 3:
                return 308, {"range": "bytes=0-11"}, b""
            return 200, {}, json.dumps({"id": "finalFileId999", "name": local_bin.name}).encode()
        raise AssertionError(f"Unexpected call: {method} {url}")

    monkeypatch.setattr(backup_gdrive, "_http_request", _fake_upload_http)
    res = backup_gdrive.upload(target, str(local_bin))
    assert res["remote_file"] == "finalFileId999"
    # Second request started at byte 4 (honoring Range: bytes=0-3), not byte 8!
    assert put_ranges[0] == "bytes 0-7/16"
    assert put_ranges[1] == "bytes 4-11/16"
    assert put_ranges[2] == "bytes 4-11/16"
    assert put_ranges[3] == "bytes 12-15/16"

    # Y9: Final PUT returning 308 (never finalized) must raise GoogleDriveError
    def _fake_incomplete_http(url, *, method="GET", headers=None, data=None, timeout=30):
        if "application%2Fvnd.google-apps.folder" in url:
            return 200, {}, json.dumps({"files": [{"id": "subFolder12345"}]}).encode()
        if "uploadType=resumable" in url:
            return 200, {"location": "https://www.googleapis.com/upload/session/inc"}, b""
        return 308, {"range": "bytes=0-15"}, b""

    monkeypatch.setattr(backup_gdrive, "_http_request", _fake_incomplete_http)
    with pytest.raises(backup_gdrive.GoogleDriveError, match="did not finalize"):
        backup_gdrive.upload(target, str(local_bin))

    # Y10: list_files must NOT create missing subfolders and MUST paginate nextPageToken + escape backslashes
    assert backup_gdrive._escape_drive_query("a\\b'c") == "a\\\\b\\'c"
    post_calls: list[str] = []

    def _fake_list_missing_sub(url, *, method="GET", headers=None, data=None, timeout=30):
        if method == "POST":
            post_calls.append(url)
        return 200, {}, json.dumps({"files": []}).encode()

    monkeypatch.setattr(backup_gdrive, "_http_request", _fake_list_missing_sub)
    assert backup_gdrive.list_files(target, "nonexistent") == []
    assert post_calls == [], "list_files must never create folders as a side effect"

    page_calls = []

    def _fake_paginated(url, *, method="GET", headers=None, data=None, timeout=30):
        page_calls.append(url)
        if "mimeType+%3D+" in url:
            return 200, {}, json.dumps({"files": [{"id": "subFolder12345"}]}).encode()
        if "pageToken=page2" in url:
            return 200, {}, json.dumps({
                "files": [{"id": "file2Id12345", "name": "b.tar.gz", "size": "20", "modifiedTime": "2026-12-20T00:00:00Z"}]
            }).encode()
        return 200, {}, json.dumps({
            "nextPageToken": "page2",
            "files": [{"id": "file1Id12345", "name": "a.tar.gz", "size": "10", "modifiedTime": "2026-12-21T00:00:00Z"}],
        }).encode()

    monkeypatch.setattr(backup_gdrive, "_http_request", _fake_paginated)
    listed = backup_gdrive.list_files(target)
    assert [r["name"] for r in listed] == ["a.tar.gz", "b.tar.gz"]
    assert any("pageToken=page2" in u for u in page_calls)


def test_x12_gdrive_wired_in_scheduler_and_restore_sources(tmp_path, monkeypatch):
    db = _make_db()
    oauth_json = json.dumps({"type": "oauth2", "client_id": "c", "client_secret": "s", "refresh_token": "r"})
    target = SftpBackupTarget(
        name="GDrive Sched",
        kind="gdrive",
        is_active=True,
        host="",
        port=22,
        username="",
        remote_path="/backups",
        bucket="1AbCdEfGhIjKlMnOpQrStUvWxYz",
        secret_key=encrypt(oauth_json),
        prefix="spanel",
    )
    db.add(target)
    db.commit()
    db.refresh(target)

    sched = BackupSchedule(
        user_id=None,
        all_users=True,
        target_id=target.id,
        schedule="0 2 * * *",
        retention=7,
        is_active=True,
    )
    db.add(sched)
    db.commit()

    archive = tmp_path / "user-alice-20261221020000.tar.gz"
    archive.write_bytes(b"ARCHIVE_BYTES")

    uploaded_calls: list[dict] = []
    monkeypatch.setattr(
        backup_gdrive,
        "upload",
        lambda t, local_file, remote_name=None, subpath=None: (
            uploaded_calls.append({"kind": t.kind, "remote_name": remote_name, "subpath": subpath})
            or {"remote_file": "driveFileId12345", "name": remote_name, "size": 13}
        ),
    )

    dest = backup_scheduler._upload_if_configured(db, sched, str(archive), username="alice")
    assert dest == "GDrive Sched:driveFileId12345"
    assert len(uploaded_calls) == 1
    assert uploaded_calls[0]["kind"] == "gdrive"

    # restore_sources: list_source, push, and fetch all support kind='gdrive'
    monkeypatch.setattr(
        backup_gdrive,
        "list_all_archives",
        lambda t: [
            {
                "name": "user-alice-2026-12-21.tar.gz",
                "file_id": "driveFileId12345",
                "folder_id": "folderId999",
                "key": "driveFileId12345/user-alice-2026-12-21.tar.gz",
                "size": 13,
                "modified": "2026-12-21T02:00:00Z",
                "username": "alice",
                "hostname": "srv1",
            }
        ],
    )
    listed = restore_sources.list_source({"kind": "target", "target_id": target.id}, db)
    assert listed["location"].startswith("gdrive://1AbCdEfGhIjKlMnOpQrStUvWxYz")
    assert len(listed["items"]) == 1
    assert listed["items"][0]["key"] == "driveFileId12345/user-alice-2026-12-21.tar.gz"

    pushed = restore_sources.push({"kind": "target", "target_id": target.id}, str(archive), db)
    assert pushed == "driveFileId12345"

    # fetch() streams from Google Drive into restore staging dir
    from app.core.config import settings as _settings

    monkeypatch.setattr(_settings, "command_dry_run", False)
    monkeypatch.setattr(_settings, "backup_root", str(tmp_path))
    monkeypatch.setattr(
        backup_gdrive,
        "download",
        lambda t, fid, dst: (Path(dst).write_bytes(b"RESTORED_FROM_GDRIVE") and dst) or dst,
    )
    fetched_path, is_copy = restore_sources.fetch(
        {"kind": "target", "target_id": target.id},
        "driveFileId12345/user-alice-2026-12-21.tar.gz",
        13,
        db,
    )
    assert is_copy is True
    assert Path(fetched_path).read_bytes() == b"RESTORED_FROM_GDRIVE"


def test_x11_y12_y13_ssh_migration_safety_and_panel_guards(tmp_path, monkeypatch):
    # Y12: Anchored patterns never use unanchored *{acct}* so 'ann' cannot match 'joann'
    import fnmatch

    ann_pats = ssh_migrate._anchored_archive_patterns("cpanel", "ann") + ssh_migrate._anchored_archive_patterns("directadmin", "ann")
    assert all(not fnmatch.fnmatch("cpmove-joann.tar.gz", p) for p in ann_pats)
    assert all(not fnmatch.fnmatch("user.admin.joann.tar.zst", p) for p in ann_pats)
    assert any(fnmatch.fnmatch("cpmove-ann.tar.gz", p) for p in ann_pats)
    assert any(fnmatch.fnmatch("user.admin.ann.tar.zst", p) for p in ann_pats)

    fake_ssh = MagicMock()

    # X11: Unsupported panels (fastpanel, bpanel) without native archive are rejected instead of tar /home
    with pytest.raises(ValueError, match="not supported"):
        ssh_migrate.pull_remote_account_archive(
            fake_ssh,
            panel_type="fastpanel",
            account="alice",
            dest_dir=tmp_path,
        )

    # Y13: cPanel pull uses mktemp -d (never predictable /tmp/spanel-migrate-<acct>.tar.gz) & cleans up + avoids overwrite
    cmds: list[str] = []

    def _fake_exec(ssh, cmd, timeout=30):
        cmds.append(cmd)
        if cmd.startswith("mktemp -d"):
            return 0, "/tmp/spanel-migrate.AbCdEf\n", ""
        if "/scripts/pkgacct" in cmd:
            return 0, "/tmp/spanel-migrate.AbCdEf/cpmove-alice.tar.gz\n", ""
        if cmd.startswith("rm -rf"):
            return 0, "", ""
        return 0, "", ""

    monkeypatch.setattr(ssh_migrate, "_exec_remote", _fake_exec)

    fake_sftp = MagicMock()
    fake_sftp.stat.return_value = SimpleNamespace(st_mode=_stat.S_IFREG | 0o600, st_size=12)
    fake_sftp.get.side_effect = lambda remote, local: Path(local).write_bytes(b"CPMOVE_DATA!")
    fake_ssh.open_sftp.return_value = fake_sftp

    # Pre-create existing archive to verify Y13 non-overwriting unique filename
    existing = tmp_path / "cpmove-alice.tar.gz"
    existing.write_bytes(b"ORIGINAL_EXISTING")

    res = ssh_migrate.pull_remote_account_archive(
        fake_ssh,
        panel_type="cpanel",
        account="alice",
        dest_dir=tmp_path,
    )
    assert any("mktemp -d /tmp/spanel-migrate.XXXXXX" in c for c in cmds)
    assert any("rm -rf /tmp/spanel-migrate.AbCdEf" in c for c in cmds)
    assert existing.read_bytes() == b"ORIGINAL_EXISTING"
    assert Path(res["local_file"]).name != "cpmove-alice.tar.gz"
    assert Path(res["local_file"]).name.startswith("cpmove-alice-")
    assert Path(res["local_file"]).read_bytes() == b"CPMOVE_DATA!"

    # Y14: ssh-rsa disabled in SSH client algorithms
    assert "ssh-rsa" in ssh_migrate._SSH_DISABLED_ALGORITHMS["pubkeys"]
