"""PR-21: Google Drive API v3 Remote Backup Target (OAuth2 Refresh Token & Service Account).

Uses stdlib urllib.request + cryptography (zero extra pip dependencies). Credentials
are stored Fernet-encrypted in BackupSftpTarget.secret_key and Folder ID in .bucket.
"""

from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.core.secrets import decrypt

TOKEN_URI_DEFAULT = "https://oauth2.googleapis.com/token"
DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB resumable upload chunk
FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
TIMEOUT = 30


class GoogleDriveError(RuntimeError):
    """Raised when Google Drive authentication or file transfer fails."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def parse_credentials(target) -> dict[str, Any]:
    raw_secret = decrypt(target.secret_key) if getattr(target, "secret_key", None) else ""
    if not raw_secret or not raw_secret.strip():
        raise GoogleDriveError("Google Drive credentials JSON is missing.")
    try:
        creds = json.loads(raw_secret)
    except ValueError as exc:
        raise GoogleDriveError("Google Drive credentials must be valid JSON.") from exc
    if not isinstance(creds, dict):
        raise GoogleDriveError("Google Drive credentials must be a JSON object.")
    ctype = str(creds.get("type") or "").strip().lower()
    if ctype == "service_account" or ("private_key" in creds and "client_email" in creds):
        if not creds.get("client_email") or not creds.get("private_key"):
            raise GoogleDriveError("Service Account JSON requires client_email and private_key.")
        return {**creds, "type": "service_account"}
    if creds.get("refresh_token") and creds.get("client_id") and creds.get("client_secret"):
        return {**creds, "type": "oauth2"}
    raise GoogleDriveError(
        "Google Drive credentials must contain either Service Account fields "
        "(client_email, private_key) or OAuth2 fields (client_id, client_secret, refresh_token)."
    )


def validate_folder_id(folder_id: Optional[str]) -> str:
    clean = (folder_id or "").strip()
    if not FOLDER_ID_RE.fullmatch(clean):
        raise ValueError("Invalid Google Drive Folder ID (8-128 letters, digits, hyphens, or underscores).")
    return clean


def _build_service_account_jwt(creds: dict[str, Any]) -> str:
    now = int(time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    claims = _b64url(
        json.dumps(
            {
                "iss": creds["client_email"],
                "scope": DRIVE_SCOPE,
                "aud": creds.get("token_uri") or TOKEN_URI_DEFAULT,
                "iat": now,
                "exp": now + 3600,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{claims}".encode("ascii")
    private_key = serialization.load_pem_private_key(creds["private_key"].encode("utf-8"), password=None)
    signature = private_key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{claims}.{_b64url(signature)}"


def _http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: int = TIMEOUT,
) -> tuple[int, dict[str, str], bytes]:
    if not url.startswith("https://"):
        raise GoogleDriveError("Only HTTPS Google API URLs are permitted.")
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310 - strictly https:// Google API
            status = int(getattr(resp, "status", 200) or 200)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read()
        if exc.code == 308:  # Resumable upload chunk accepted
            resp_headers = {k.lower(): v for k, v in exc.headers.items()}
            return 308, resp_headers, body
        detail = body.decode("utf-8", errors="replace")[:250]
        raise GoogleDriveError(f"Google Drive API HTTP {exc.code}: {detail}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise GoogleDriveError(f"Google Drive network error: {exc}") from None


def get_access_token(target) -> str:
    creds = parse_credentials(target)
    token_uri = str(creds.get("token_uri") or TOKEN_URI_DEFAULT)
    if creds["type"] == "service_account":
        assertion = _build_service_account_jwt(creds)
        form = urllib.parse.urlencode(
            {
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            }
        ).encode("utf-8")
    else:
        form = urllib.parse.urlencode(
            {
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "refresh_token": creds["refresh_token"],
                "grant_type": "refresh_token",
            }
        ).encode("utf-8")
    _, _, body = _http_request(
        token_uri,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        data=form,
    )
    parsed = json.loads(body.decode("utf-8"))
    token = parsed.get("access_token")
    if not token:
        raise GoogleDriveError("Google OAuth2 response did not include an access_token.")
    return str(token)


def _auth_headers(token: str, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    hdrs = {"Authorization": f"Bearer {token}"}
    if extra:
        hdrs.update(extra)
    return hdrs


def _ensure_subfolder(token: str, parent_id: str, subpath: Optional[str]) -> str:
    current = parent_id
    clean = (subpath or "").strip().strip("/")
    if not clean:
        return current
    for part in [p for p in clean.split("/") if p and p not in (".", "..")]:
        safe_part = part.replace("'", "\\'")
        q = (
            f"'{current}' in parents and name = '{safe_part}' "
            "and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        qs = urllib.parse.urlencode({"q": q, "fields": "files(id,name)", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
        _, _, body = _http_request(f"{DRIVE_API_BASE}/files?{qs}", headers=_auth_headers(token))
        files = json.loads(body.decode("utf-8")).get("files") or []
        if files:
            current = files[0]["id"]
            continue
        meta = json.dumps(
            {
                "name": part,
                "mimeType": "application/vnd.google-apps.folder",
                "parents": [current],
            }
        ).encode("utf-8")
        _, _, created = _http_request(
            f"{DRIVE_API_BASE}/files?supportsAllDrives=true&fields=id",
            method="POST",
            headers=_auth_headers(token, {"Content-Type": "application/json; charset=UTF-8"}),
            data=meta,
        )
        current = json.loads(created.decode("utf-8"))["id"]
    return current


def check(target) -> dict[str, Any]:
    folder_id = validate_folder_id(getattr(target, "bucket", None))
    token = get_access_token(target)
    qs = urllib.parse.urlencode({"fields": "id,name,mimeType", "supportsAllDrives": "true"})
    _, _, body = _http_request(f"{DRIVE_API_BASE}/files/{folder_id}?{qs}", headers=_auth_headers(token))
    info = json.loads(body.decode("utf-8"))
    if info.get("mimeType") != "application/vnd.google-apps.folder":
        raise GoogleDriveError("Configured Google Drive ID is not a folder.")
    return {"ok": True, "folder_id": info.get("id"), "folder_name": info.get("name", "")}


def list_files(
    target,
    subpath: Optional[str] = None,
    *,
    suffixes: tuple[str, ...] = (".tar.gz",),
) -> list[dict[str, Any]]:
    folder_id = validate_folder_id(getattr(target, "bucket", None))
    token = get_access_token(target)
    prefix = "/".join(p for p in [getattr(target, "prefix", "") or "", subpath or ""] if p.strip("/"))
    parent_id = _ensure_subfolder(token, folder_id, prefix) if prefix else folder_id
    q = f"'{parent_id}' in parents and trashed = false and mimeType != 'application/vnd.google-apps.folder'"
    qs = urllib.parse.urlencode(
        {
            "q": q,
            "fields": "files(id,name,size,modifiedTime)",
            "orderBy": "modifiedTime desc",
            "pageSize": "200",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
    )
    _, _, body = _http_request(f"{DRIVE_API_BASE}/files?{qs}", headers=_auth_headers(token))
    rows: list[dict[str, Any]] = []
    for item in json.loads(body.decode("utf-8")).get("files") or []:
        name = str(item.get("name") or "")
        if not name.endswith(suffixes):
            continue
        rows.append(
            {
                "name": name,
                "key": str(item.get("id") or ""),
                "size": int(item.get("size") or 0),
                "modified": str(item.get("modifiedTime") or ""),
            }
        )
    return rows


def upload(
    target,
    local_file: str,
    *,
    remote_name: Optional[str] = None,
    subpath: Optional[str] = None,
) -> dict[str, Any]:
    path = Path(local_file)
    if not path.is_file():
        raise FileNotFoundError("Local backup file not found")
    folder_id = validate_folder_id(getattr(target, "bucket", None))
    token = get_access_token(target)
    prefix = "/".join(p for p in [getattr(target, "prefix", "") or "", subpath or ""] if p.strip("/"))
    parent_id = _ensure_subfolder(token, folder_id, prefix) if prefix else folder_id

    name = remote_name or path.name
    total_size = path.stat().st_size
    metadata = json.dumps({"name": name, "parents": [parent_id]}).encode("utf-8")
    _, init_headers, _ = _http_request(
        f"{DRIVE_UPLOAD_BASE}?uploadType=resumable&supportsAllDrives=true&fields=id,name,size",
        method="POST",
        headers=_auth_headers(
            token,
            {
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": "application/gzip",
                "X-Upload-Content-Length": str(total_size),
            },
        ),
        data=metadata,
    )
    session_uri = init_headers.get("location")
    if not session_uri:
        raise GoogleDriveError("Google Drive did not return a resumable upload Location header.")

    uploaded_meta: dict[str, Any] = {}
    with path.open("rb") as fh:
        offset = 0
        while True:
            chunk = fh.read(CHUNK_SIZE)
            if not chunk:
                if total_size == 0:
                    _, _, body = _http_request(
                        session_uri,
                        method="PUT",
                        headers={"Content-Length": "0"},
                        data=b"",
                    )
                    uploaded_meta = json.loads(body.decode("utf-8")) if body else {}
                break
            end = offset + len(chunk) - 1
            status, _, body = _http_request(
                session_uri,
                method="PUT",
                headers={
                    "Content-Length": str(len(chunk)),
                    "Content-Range": f"bytes {offset}-{end}/{total_size}",
                },
                data=chunk,
                timeout=120,
            )
            offset += len(chunk)
            if status in (200, 201):
                uploaded_meta = json.loads(body.decode("utf-8")) if body else {}
                break
    return {
        "remote_file": str(uploaded_meta.get("id") or name),
        "name": name,
        "size": total_size,
    }


def download(target, file_id: str, destination: str) -> str:
    clean_id = validate_folder_id(file_id)
    token = get_access_token(target)
    out = Path(destination)
    out.parent.mkdir(parents=True, exist_ok=True)
    _, _, body = _http_request(
        f"{DRIVE_API_BASE}/files/{clean_id}?alt=media&supportsAllDrives=true",
        headers=_auth_headers(token),
        timeout=300,
    )
    out.write_bytes(body)
    return str(out)


def remove(target, file_id: str) -> None:
    clean_id = validate_folder_id(file_id)
    token = get_access_token(target)
    _http_request(
        f"{DRIVE_API_BASE}/files/{clean_id}?supportsAllDrives=true",
        method="DELETE",
        headers=_auth_headers(token),
    )
