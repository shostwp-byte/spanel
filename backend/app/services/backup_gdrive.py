"""PR-21 / R26: Google Drive API v3 Remote Backup Target (OAuth2 Refresh Token & Service Account).

Uses stdlib urllib.request + cryptography (zero extra pip dependencies). Credentials
are stored Fernet-encrypted in BackupSftpTarget.secret_key and Folder ID in .bucket.

Security & Reliability (Round 26):
- X9: Token endpoint is strictly hardcoded to https://oauth2.googleapis.com/token (never
  honors user-supplied token_uri), all requests validate an explicit Google API hostname
  allowlist, HTTP redirects (3xx) are blocked, and raw HTTP error bodies are never reflected.
- X13: download() streams directly to disk in 1 MB chunks (never buffers archives in RAM).
- Y9: Resumable upload parses HTTP 308 Range headers, retries transient 5xx with backoff,
  and requires HTTP 200/201 with a file ID to report success.
- Y10: list_files() paginates nextPageToken, never creates folders as a side effect, and
  escapes backslashes before single quotes in Drive query literals.
- Y11: Service Accounts using drive.file scope require a Google Workspace Shared Drive
  (personal My Drive has no Service Account storage quota).
"""

from __future__ import annotations

import base64
import hashlib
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

GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
TOKEN_URI_DEFAULT = GOOGLE_TOKEN_URI
DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
ALLOWED_GOOGLE_HOSTS = frozenset({"oauth2.googleapis.com", "www.googleapis.com"})
CHUNK_SIZE = 8 * 1024 * 1024  # 8 MB resumable upload chunk
DOWNLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB streaming download chunk
FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
_RANGE_HEADER_RE = re.compile(r"^bytes=0-(\d+)$")
TIMEOUT = 30
MAX_LIST_PAGES = 50
UPLOAD_MAX_RETRIES = 3


class GoogleDriveError(RuntimeError):
    """Raised when Google Drive authentication or file transfer fails."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse HTTP redirects so outbound requests cannot be steered off Google hosts (X9)."""

    def _reject(self, code: int) -> None:
        raise GoogleDriveError(f"Google Drive API returned disallowed HTTP redirect ({code}).")

    def http_error_301(self, req, fp, code, msg, headers):
        self._reject(code)

    def http_error_302(self, req, fp, code, msg, headers):
        self._reject(code)

    def http_error_303(self, req, fp, code, msg, headers):
        self._reject(code)

    def http_error_307(self, req, fp, code, msg, headers):
        self._reject(code)

    def http_error_308(self, req, fp, code, msg, headers):
        # Google Drive resumable upload uses HTTP 308 ("Resume Incomplete") with a Range header.
        # Reject 308 if it attempts a redirect via Location/URI; otherwise propagate HTTPError(308).
        lower_keys = {k.lower() for k in headers.keys()}
        if "location" in lower_keys or "uri" in lower_keys:
            self._reject(code)
        raise urllib.error.HTTPError(req.full_url, code, msg, headers, fp)


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _escape_drive_query(value: str) -> str:
    """Escape backslashes first, then single quotes for Drive API v3 query strings (Y10)."""
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _validate_google_url(url: str) -> str:
    """Ensure every outbound request strictly targets an allowlisted HTTPS Google API host (X9)."""
    parsed = urllib.parse.urlparse(url or "")
    if parsed.scheme.lower() != "https":
        raise GoogleDriveError("Only HTTPS Google API URLs are permitted.")
    if parsed.username is not None or parsed.password is not None:
        raise GoogleDriveError("URL credentials are not permitted for Google API requests.")
    if parsed.port not in (None, 443):
        raise GoogleDriveError("Non-standard ports are not permitted for Google API requests.")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_GOOGLE_HOSTS:
        raise GoogleDriveError(f"Disallowed Google API host: {host or '<empty>'}")
    return url


def _sanitize_error_detail(status_code: int, body: bytes) -> str:
    """Extract only safe Google JSON error metadata; never reflect raw upstream bodies (X9)."""
    try:
        parsed = json.loads(body.decode("utf-8", errors="strict"))
    except Exception:
        return f"HTTP {status_code}"
    if isinstance(parsed, dict):
        err = parsed.get("error")
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("status") or "").strip()
            if msg:
                return f"HTTP {status_code}: {msg[:160]}"
        elif isinstance(err, str) and err.strip():
            desc = str(parsed.get("error_description") or "").strip()
            summary = f"{err.strip()} ({desc[:120]})" if desc else err.strip()
            return f"HTTP {status_code}: {summary[:160]}"
    return f"HTTP {status_code}"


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
                "aud": GOOGLE_TOKEN_URI,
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


def _open_google_url(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: int = TIMEOUT,
):
    """Open an allowlisted HTTPS Google URL with redirects disabled (X9)."""
    safe_url = _validate_google_url(url)
    req = urllib.request.Request(safe_url, data=data, method=method, headers=headers or {})
    return _NO_REDIRECT_OPENER.open(req, timeout=timeout)  # nosec B310 - allowlisted https:// Google API, no redirects


def _http_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: int = TIMEOUT,
) -> tuple[int, dict[str, str], bytes]:
    _validate_google_url(url)
    try:
        with _open_google_url(url, method=method, headers=headers, data=data, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return status, resp_headers, resp.read()
    except GoogleDriveError:
        raise
    except urllib.error.HTTPError as exc:
        body = exc.read()
        if exc.code == 308:  # Resumable upload chunk accepted ("Resume Incomplete")
            resp_headers = {k.lower(): v for k, v in exc.headers.items()}
            return 308, resp_headers, body
        detail = _sanitize_error_detail(exc.code, body)
        raise GoogleDriveError(f"Google Drive API error ({detail})") from None
    except (urllib.error.URLError, OSError) as exc:
        raise GoogleDriveError(f"Google Drive network error: {type(exc).__name__}") from None


def get_access_token(target) -> str:
    creds = parse_credentials(target)
    # X9: Never honor creds["token_uri"]; always exchange tokens strictly at Google's fixed endpoint.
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
        GOOGLE_TOKEN_URI,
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


def _resolve_subfolder(token: str, parent_id: str, subpath: Optional[str], *, create: bool) -> Optional[str]:
    """Walk subpath folders under parent_id. When create=False, returns None if any folder is missing (Y10)."""
    current = parent_id
    clean = (subpath or "").strip().strip("/")
    if not clean:
        return current
    for part in [p for p in clean.split("/") if p and p not in (".", "..")]:
        safe_part = _escape_drive_query(part)
        q = (
            f"'{current}' in parents and name = '{safe_part}' "
            "and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        )
        qs = urllib.parse.urlencode(
            {
                "q": q,
                "fields": "files(id,name)",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
        )
        _, _, body = _http_request(f"{DRIVE_API_BASE}/files?{qs}", headers=_auth_headers(token))
        files = json.loads(body.decode("utf-8")).get("files") or []
        if files:
            current = files[0]["id"]
            continue
        if not create:
            return None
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


def _ensure_subfolder(token: str, parent_id: str, subpath: Optional[str]) -> str:
    resolved = _resolve_subfolder(token, parent_id, subpath, create=True)
    assert resolved is not None
    return resolved


def check(target) -> dict[str, Any]:
    folder_id = validate_folder_id(getattr(target, "bucket", None))
    token = get_access_token(target)
    qs = urllib.parse.urlencode({"fields": "id,name,mimeType", "supportsAllDrives": "true"})
    _, _, body = _http_request(f"{DRIVE_API_BASE}/files/{folder_id}?{qs}", headers=_auth_headers(token))
    info = json.loads(body.decode("utf-8"))
    if info.get("mimeType") != "application/vnd.google-apps.folder":
        raise GoogleDriveError("Configured Google Drive ID is not a folder.")
    return {"ok": True, "folder_id": info.get("id"), "folder_name": info.get("name", "")}


def _list_folder_children(token: str, parent_id: str, *, folders_only: bool = False) -> list[dict[str, Any]]:
    """Paginate all children of a Drive folder across nextPageToken (Y10)."""
    mime_clause = (
        "mimeType = 'application/vnd.google-apps.folder'"
        if folders_only
        else "mimeType != 'application/vnd.google-apps.folder'"
    )
    q = f"'{parent_id}' in parents and trashed = false and {mime_clause}"
    items: list[dict[str, Any]] = []
    page_token: Optional[str] = None
    for _ in range(MAX_LIST_PAGES):
        params: dict[str, str] = {
            "q": q,
            "fields": "nextPageToken,files(id,name,size,modifiedTime)",
            "orderBy": "modifiedTime desc",
            "pageSize": "200",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if page_token:
            params["pageToken"] = page_token
        qs = urllib.parse.urlencode(params)
        _, _, body = _http_request(f"{DRIVE_API_BASE}/files?{qs}", headers=_auth_headers(token))
        parsed = json.loads(body.decode("utf-8"))
        items.extend(parsed.get("files") or [])
        page_token = parsed.get("nextPageToken")
        if not page_token:
            break
    return items


def list_files(
    target,
    subpath: Optional[str] = None,
    *,
    suffixes: tuple[str, ...] = (".tar.gz",),
) -> list[dict[str, Any]]:
    folder_id = validate_folder_id(getattr(target, "bucket", None))
    token = get_access_token(target)
    prefix = "/".join(p for p in [getattr(target, "prefix", "") or "", subpath or ""] if p.strip("/"))
    # Y10: Read-only listing must never create missing subfolders on Drive.
    parent_id = _resolve_subfolder(token, folder_id, prefix, create=False) if prefix else folder_id
    if not parent_id:
        return []
    rows: list[dict[str, Any]] = []
    for item in _list_folder_children(token, parent_id, folders_only=False):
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


def list_all_archives(
    target,
    *,
    suffixes: tuple[str, ...] = (".tar.gz",),
) -> list[dict[str, Any]]:
    """List backup archives at root, <user>/, and <hostname>/<user>/ under target prefix (X12)."""
    folder_id = validate_folder_id(getattr(target, "bucket", None))
    token = get_access_token(target)
    prefix = (getattr(target, "prefix", "") or "").strip().strip("/")
    root_id = _resolve_subfolder(token, folder_id, prefix, create=False) if prefix else folder_id
    if not root_id:
        return []

    rows: list[dict[str, Any]] = []

    def _collect(folder_obj_id: str, username: str = "", hostname: str = "") -> None:
        for item in _list_folder_children(token, folder_obj_id, folders_only=False):
            name = str(item.get("name") or "")
            fid = str(item.get("id") or "")
            if not fid or not name.endswith(suffixes):
                continue
            rows.append(
                {
                    "name": name,
                    "file_id": fid,
                    "folder_id": folder_obj_id,
                    "key": f"{fid}/{name}",
                    "size": int(item.get("size") or 0),
                    "modified": str(item.get("modifiedTime") or ""),
                    "username": username,
                    "hostname": hostname,
                }
            )

    _collect(root_id)
    for lvl1 in _list_folder_children(token, root_id, folders_only=True):
        lvl1_id = str(lvl1.get("id") or "")
        lvl1_name = str(lvl1.get("name") or "")
        if not lvl1_id or lvl1_name.startswith("."):
            continue
        _collect(lvl1_id, username=lvl1_name)
        for lvl2 in _list_folder_children(token, lvl1_id, folders_only=True):
            lvl2_id = str(lvl2.get("id") or "")
            lvl2_name = str(lvl2.get("name") or "")
            if not lvl2_id or lvl2_name.startswith("."):
                continue
            _collect(lvl2_id, username=lvl2_name, hostname=lvl1_name)
    return rows


def _put_chunk_with_retry(
    session_uri: str,
    headers: dict[str, str],
    chunk: bytes,
    *,
    timeout: int = 120,
) -> tuple[int, dict[str, str], bytes]:
    """Send a resumable upload chunk with transient 5xx / network retry (Y9)."""
    last_exc: Optional[Exception] = None
    for attempt in range(1, UPLOAD_MAX_RETRIES + 1):
        try:
            return _http_request(
                session_uri,
                method="PUT",
                headers=headers,
                data=chunk,
                timeout=timeout,
            )
        except GoogleDriveError as exc:
            msg = str(exc)
            is_transient = any(code in msg for code in ("HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "network error"))
            last_exc = exc
            if not is_transient or attempt >= UPLOAD_MAX_RETRIES:
                raise
            time.sleep(0.5 * attempt)
    assert last_exc is not None
    raise last_exc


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
    # X9: Validate session_uri host before streaming bytes to it.
    _validate_google_url(session_uri)

    uploaded_meta: dict[str, Any] = {}
    final_status = 0
    with path.open("rb") as fh:
        if total_size == 0:
            final_status, _, body = _put_chunk_with_retry(
                session_uri,
                {"Content-Length": "0"},
                b"",
                timeout=120,
            )
            uploaded_meta = json.loads(body.decode("utf-8")) if body else {}
        else:
            offset = 0
            stalled_turns = 0
            while offset < total_size:
                fh.seek(offset)
                chunk = fh.read(CHUNK_SIZE)
                if not chunk:
                    break
                end = offset + len(chunk) - 1
                status, resp_headers, body = _put_chunk_with_retry(
                    session_uri,
                    {
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {offset}-{end}/{total_size}",
                    },
                    chunk,
                    timeout=120,
                )
                final_status = status
                if status in (200, 201):
                    uploaded_meta = json.loads(body.decode("utf-8")) if body else {}
                    offset = total_size
                    break
                if status == 308:
                    # Y9 & P3-5: Honor Range header from Google to know exact committed byte offset.
                    # Per Google resumable upload spec, HTTP 308 WITHOUT a Range header means
                    # zero bytes were committed for this session so far — NEVER advance offset!
                    range_hdr = resp_headers.get("range", "").strip()
                    m = _RANGE_HEADER_RE.match(range_hdr)
                    next_offset = int(m.group(1)) + 1 if m else offset
                    if next_offset <= offset:
                        stalled_turns += 1
                        if stalled_turns > UPLOAD_MAX_RETRIES:
                            raise GoogleDriveError("Google Drive resumable upload stalled without byte progress.")
                    else:
                        stalled_turns = 0
                    offset = next_offset
                    continue
                raise GoogleDriveError(f"Unexpected HTTP {status} during Google Drive upload.")

    # Y9: Never report success if final PUT did not return 200/201 with a file ID.
    if final_status not in (200, 201) or not uploaded_meta.get("id"):
        raise GoogleDriveError(
            f"Google Drive upload did not finalize (HTTP {final_status or 'incomplete'})."
        )
    return {
        "remote_file": str(uploaded_meta["id"]),
        "name": name,
        "size": total_size,
    }


def _fetch_file_integrity_meta(token: str, file_id: str) -> tuple[Optional[int], Optional[str]]:
    """Fetch expected byte size and md5Checksum from Google Drive metadata (Z8)."""
    meta_url = f"{DRIVE_API_BASE}/files/{file_id}?fields=size,md5Checksum&supportsAllDrives=true"
    try:
        with _open_google_url(meta_url, headers=_auth_headers(token), timeout=TIMEOUT) as resp:
            raw = resp.read(65536)
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            return None, None
        raw_size = parsed.get("size")
        expected_size = int(raw_size) if raw_size is not None and str(raw_size).isdigit() else None
        raw_md5 = str(parsed.get("md5Checksum") or "").strip().lower()
        expected_md5 = raw_md5 if len(raw_md5) == 32 else None
        return expected_size, expected_md5
    except (ValueError, UnicodeDecodeError):
        return None, None


def download(target, file_id: str, destination: str) -> str:
    """Stream a Google Drive file directly to disk in 1 MB chunks with size & MD5 integrity checks (X13 & Z8)."""
    clean_id = validate_folder_id(file_id)
    token = get_access_token(target)
    out = Path(destination)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out.with_name(f".{out.name}.part")
    url = f"{DRIVE_API_BASE}/files/{clean_id}?alt=media&supportsAllDrives=true"
    try:
        meta_size, meta_md5 = _fetch_file_integrity_meta(token, clean_id)
        bytes_written = 0
        md5_hash = hashlib.md5(usedforsecurity=False)
        content_length: Optional[int] = None
        with _open_google_url(url, headers=_auth_headers(token), timeout=300) as resp:
            resp_headers = getattr(resp, "headers", None)
            if resp_headers is not None:
                cl_raw = resp_headers.get("Content-Length") or resp_headers.get("content-length")
                if cl_raw is not None and str(cl_raw).strip().isdigit():
                    content_length = int(str(cl_raw).strip())
            with tmp_out.open("wb") as fh:
                while True:
                    chunk = resp.read(DOWNLOAD_CHUNK_SIZE)
                    if not chunk:
                        break
                    fh.write(chunk)
                    bytes_written += len(chunk)
                    if meta_md5:
                        md5_hash.update(chunk)

        if content_length is not None and bytes_written != content_length:
            raise GoogleDriveError(
                f"Google Drive download truncated ({bytes_written}/{content_length} bytes received)."
            )
        if meta_size is not None and bytes_written != meta_size:
            raise GoogleDriveError(
                f"Google Drive download size mismatch ({bytes_written}/{meta_size} bytes received)."
            )
        if meta_md5 is not None and md5_hash.hexdigest().lower() != meta_md5:
            raise GoogleDriveError("Google Drive download MD5 checksum mismatch (corrupted transfer).")

        tmp_out.replace(out)
        return str(out)
    except GoogleDriveError:
        tmp_out.unlink(missing_ok=True)
        raise
    except urllib.error.HTTPError as exc:
        tmp_out.unlink(missing_ok=True)
        body = exc.read()
        detail = _sanitize_error_detail(exc.code, body)
        raise GoogleDriveError(f"Google Drive download error ({detail})") from None
    except (urllib.error.URLError, OSError) as exc:
        tmp_out.unlink(missing_ok=True)
        raise GoogleDriveError(f"Google Drive download failed: {type(exc).__name__}") from None


def remove(target, file_id: str) -> None:
    clean_id = validate_folder_id(file_id)
    token = get_access_token(target)
    _http_request(
        f"{DRIVE_API_BASE}/files/{clean_id}?supportsAllDrives=true",
        method="DELETE",
        headers=_auth_headers(token),
    )
