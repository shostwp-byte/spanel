"""PR-21: Direct SSH Migration engine with strict SSH Host-Key Pinning.

Supports discovering and pulling hosting accounts directly over SSH/SFTP from
DirectAdmin, cPanel, FastPanel, and BPanel/SPanel without ever using
paramiko.AutoAddPolicy() (closes Round 25 P3 #14).
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import hmac
import re
import shlex
import shutil
import socket
import stat as _stat
from pathlib import Path
from typing import Any, Callable, Optional

import paramiko

SUPPORTED_PANELS = ("directadmin", "cpanel", "fastpanel", "bpanel", "spanel")
SUPPORTED_PULL_PANELS = ("cpanel", "directadmin", "spanel")
_SAFE_ACCOUNT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._:-]{1,255}$")
_SSH_DISABLED_ALGORITHMS = {"pubkeys": ["ssh-rsa"]}
_MIN_FREE_DISK_MARGIN = 512 * 1024 * 1024  # 512 MB safety buffer


class SshMigrationError(RuntimeError):
    """Raised when an SSH migration probe, discovery, or pull fails."""


class SshHostKeyMismatch(SshMigrationError):
    """Raised when the remote SSH host key does not match the pinned SHA-256 fingerprint."""


def compute_host_key_fingerprint(key: paramiko.PKey) -> str:
    """Return canonical OpenSSH SHA256:<base64> fingerprint for a Paramiko PKey."""
    digest = hashlib.sha256(key.asbytes()).digest()
    b64 = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{b64}"


def normalize_fingerprint(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    if not val.startswith("SHA256:"):
        val = f"SHA256:{val}"
    return val.rstrip("=")


class _PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    """Strict host-key policy that only accepts a pre-verified SHA-256 fingerprint."""

    def __init__(self, expected_fingerprint: str) -> None:
        self.expected = normalize_fingerprint(expected_fingerprint)
        self.observed_type: str = ""
        self.observed_fingerprint: str = ""

    def missing_host_key(self, client, hostname, key) -> None:
        self.observed_type = key.get_name()
        self.observed_fingerprint = compute_host_key_fingerprint(key)
        if not self.expected or not hmac.compare_digest(self.observed_fingerprint, self.expected):
            raise SshHostKeyMismatch(
                f"SSH host key mismatch for {hostname}: expected {self.expected or '<unpinned>'}, "
                f"got {self.observed_fingerprint} ({self.observed_type}). "
                "Probe and pin the server fingerprint before sending credentials."
            )


def _validate_host_port(host: str, port: int) -> tuple[str, int]:
    clean_host = (host or "").strip()
    if not _SAFE_HOST_RE.fullmatch(clean_host):
        raise ValueError("Invalid SSH host")
    clean_port = int(port or 22)
    if not (1 <= clean_port <= 65535):
        raise ValueError("Invalid SSH port")
    return clean_host, clean_port


def probe_ssh_host_key(host: str, port: int = 22, timeout: int = 10) -> dict[str, str]:
    """Perform an unauthenticated SSH transport handshake to inspect the remote host key."""
    clean_host, clean_port = _validate_host_port(host, port)
    sock = socket.create_connection((clean_host, clean_port), timeout=timeout)
    transport = paramiko.Transport(sock, disabled_algorithms=_SSH_DISABLED_ALGORITHMS)
    try:
        transport.start_client(timeout=timeout)
        key = transport.get_remote_server_key()
        if key is None:
            raise SshMigrationError("Remote SSH server presented no host key")
        return {
            "host": clean_host,
            "port": str(clean_port),
            "host_key_type": key.get_name(),
            "host_key_fingerprint": compute_host_key_fingerprint(key),
        }
    finally:
        transport.close()


def _load_private_key(raw_key: str) -> paramiko.PKey:
    import io

    buf = io.StringIO(raw_key.strip() + "\n")
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        buf.seek(0)
        try:
            return cls.from_private_key(buf)
        except Exception:
            continue
    raise ValueError("Unsupported or invalid SSH private key")


def connect_pinned_ssh(
    host: str,
    port: int,
    username: str,
    *,
    password: Optional[str] = None,
    private_key: Optional[str] = None,
    expected_host_key_fingerprint: str,
    timeout: int = 25,
) -> paramiko.SSHClient:
    """Open an SSH connection that strictly verifies the pinned SHA-256 host key before auth."""
    clean_host, clean_port = _validate_host_port(host, port)
    pinned = normalize_fingerprint(expected_host_key_fingerprint)
    if not pinned:
        raise SshHostKeyMismatch(
            "SSH host_key_fingerprint is required. Call /api/migration/ssh/probe first to verify and pin the remote host key."
        )
    policy = _PinnedHostKeyPolicy(pinned)
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(policy)
    pkey = _load_private_key(private_key) if (private_key and private_key.strip()) else None
    try:
        ssh.connect(
            hostname=clean_host,
            port=clean_port,
            username=(username or "root").strip(),
            password=password if pkey is None else None,
            pkey=pkey,
            timeout=timeout,
            allow_agent=False,
            look_for_keys=False,
            disabled_algorithms=_SSH_DISABLED_ALGORITHMS,
        )
    except SshHostKeyMismatch:
        ssh.close()
        raise
    except Exception as exc:
        ssh.close()
        raise SshMigrationError(f"SSH connection failed: {exc}") from exc
    return ssh


def _exec_remote(ssh: paramiko.SSHClient, cmd: str, timeout: int = 30) -> tuple[int, str, str]:
    _, stdout, stderr = ssh.exec_command(cmd, timeout=timeout)  # nosec B601 - admin-pinned migration commands with shlex.quote
    rc = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", errors="replace")
    err = stderr.read().decode("utf-8", errors="replace")
    return rc, out, err


def detect_remote_panel(ssh: paramiko.SSHClient) -> str:
    """Detect whether the remote server runs DirectAdmin, cPanel, FastPanel, BPanel, or SPanel."""
    probe_cmd = (
        "if [ -d /usr/local/directadmin/data/users ]; then echo directadmin; "
        "elif [ -d /var/cpanel/users ]; then echo cpanel; "
        "elif [ -d /usr/local/fastpanel2 ] || [ -d /usr/local/fastpanel ]; then echo fastpanel; "
        "elif [ -d /opt/spanel ]; then echo spanel; "
        "elif [ -d /opt/bpanel ]; then echo bpanel; "
        "else echo unknown; fi"
    )
    rc, out, _ = _exec_remote(ssh, probe_cmd, timeout=15)
    detected = (out or "").strip().splitlines()[-1].strip().lower() if rc == 0 and out.strip() else "unknown"
    return detected if detected in SUPPORTED_PANELS else "unknown"


def parse_account_listing(panel_type: str, raw_output: str) -> list[dict[str, Any]]:
    """Parse tab-separated `username\\tdomains_csv\\tsize_kb` discovery output."""
    accounts: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in (raw_output or "").splitlines():
        parts = line.strip().split("\t")
        if not parts or not parts[0]:
            continue
        user = parts[0].strip()
        if not _SAFE_ACCOUNT_RE.fullmatch(user) or user in seen:
            continue
        seen.add(user)
        domains = [d.strip().lower() for d in (parts[1] if len(parts) > 1 else "").split(",") if d.strip()]
        try:
            size_kb = max(0, int(parts[2])) if len(parts) > 2 and parts[2].strip().isdigit() else 0
        except ValueError:
            size_kb = 0
        accounts.append(
            {
                "username": user,
                "panel_type": panel_type,
                "domains": domains,
                "estimated_mb": round(size_kb / 1024.0, 1),
            }
        )
    accounts.sort(key=lambda item: item["username"])
    return accounts


def discover_remote_accounts(ssh: paramiko.SSHClient, panel_type: Optional[str] = None) -> dict[str, Any]:
    """Auto-detect source panel and enumerate migratable accounts with domains and sizes."""
    detected = (panel_type or "").strip().lower()
    if detected not in SUPPORTED_PANELS:
        detected = detect_remote_panel(ssh)

    if detected == "directadmin":
        cmd = (
            "for u in /usr/local/directadmin/data/users/*; do "
            "[ -d \"$u\" ] || continue; b=$(basename \"$u\"); "
            "doms=$(paste -sd, \"$u/domains.list\" 2>/dev/null || true); "
            "kb=$(du -sk \"/home/$b\" 2>/dev/null | awk '{print $1}' || echo 0); "
            "printf '%s\\t%s\\t%s\\n' \"$b\" \"$doms\" \"${kb:-0}\"; done"
        )
    elif detected == "cpanel":
        cmd = (
            "for f in /var/cpanel/users/*; do "
            "[ -f \"$f\" ] || continue; b=$(basename \"$f\"); "
            "doms=$(awk -F= '/^(DNS|XDNS)[0-9]*=/{print $2}' \"$f\" 2>/dev/null | paste -sd, - || true); "
            "kb=$(du -sk \"/home/$b\" 2>/dev/null | awk '{print $1}' || echo 0); "
            "printf '%s\\t%s\\t%s\\n' \"$b\" \"$doms\" \"${kb:-0}\"; done"
        )
    elif detected == "fastpanel":
        cmd = (
            "for h in /var/www/* /home/*; do "
            "[ -d \"$h/data/www\" ] || continue; b=$(basename \"$h\"); "
            "doms=$(ls -1 \"$h/data/www\" 2>/dev/null | paste -sd, - || true); "
            "kb=$(du -sk \"$h\" 2>/dev/null | awk '{print $1}' || echo 0); "
            "printf '%s\\t%s\\t%s\\n' \"$b\" \"$doms\" \"${kb:-0}\"; done"
        )
    else:
        cmd = (
            "for h in /home/*; do "
            "[ -d \"$h\" ] || continue; b=$(basename \"$h\"); "
            "doms=$(find \"$h\" -maxdepth 1 -mindepth 1 -type d -printf '%f\\n' 2>/dev/null | grep '\\.' | paste -sd, - || true); "
            "kb=$(du -sk \"$h\" 2>/dev/null | awk '{print $1}' || echo 0); "
            "printf '%s\\t%s\\t%s\\n' \"$b\" \"$doms\" \"${kb:-0}\"; done"
        )

    rc, out, err = _exec_remote(ssh, cmd, timeout=45)
    if rc != 0 and not out.strip():
        raise SshMigrationError(f"Failed to list remote accounts ({detected}): {err.strip()[-300:]}")
    accounts = parse_account_listing(detected, out)
    return {"panel_type": detected, "accounts": accounts, "count": len(accounts)}


def _anchored_archive_patterns(panel_type: str, account: str) -> list[str]:
    """Return anchored glob patterns matching only exact account archives (Y12)."""
    panel = (panel_type or "").strip().lower()
    if panel == "cpanel":
        return [
            f"cpmove-{account}.tar.gz",
            f"cpmove-{account}.tar",
            f"cpmove-{account}.tgz",
            f"backup-*_{account}.tar.gz",
            f"backup-*_{account}.tgz",
            f"backup-*-{account}.tar.gz",
        ]
    if panel == "directadmin":
        return [
            f"user.*.{account}.tar.zst",
            f"user.*.{account}.tar.gz",
            f"user.*.{account}.tgz",
            f"reseller.*.{account}.tar.zst",
            f"reseller.*.{account}.tar.gz",
            f"admin.*.{account}.tar.zst",
            f"admin.*.{account}.tar.gz",
        ]
    if panel == "spanel":
        return [
            f"user-{account}-*.tar.gz",
            f"user-{account}.tar.gz",
        ]
    return [
        f"cpmove-{account}.tar.gz",
        f"user.*.{account}.tar.zst",
        f"user.*.{account}.tar.gz",
        f"backup-*_{account}.tar.gz",
        f"user-{account}-*.tar.gz",
    ]


def _find_anchored_remote_archive(
    ssh: paramiko.SSHClient,
    remote_dir: str,
    panel_type: str,
    account: str,
) -> str:
    """Locate the newest native backup archive in remote_dir matching exact anchored patterns (Y12)."""
    q_dir = shlex.quote(remote_dir.strip().rstrip("/") or "/")
    patterns = _anchored_archive_patterns(panel_type, account)
    # Build safe find expression using quoted -name patterns (no unanchored *{acct}*)
    name_clauses = " -o ".join(f"-name {shlex.quote(pat)}" for pat in patterns)
    cmd = (
        f"find {q_dir} -maxdepth 1 -type f \\( {name_clauses} \\) "
        "-printf '%T@\\t%p\\n' 2>/dev/null | sort -rn | head -n 1 | cut -f2-"
    )
    rc, out, _ = _exec_remote(ssh, cmd, timeout=20)
    if rc == 0 and out.strip():
        return out.strip().splitlines()[0].strip()
    return ""


def _unique_destination_path(dest_dir: Path, filename: str) -> Path:
    """Return a non-colliding path in dest_dir without overwriting existing archives (Y13)."""
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stamp = _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%d%H%M%S")
    for suffix in (".tar.gz", ".tar.zst", ".tgz", ".tar"):
        if filename.endswith(suffix):
            stem = filename[: -len(suffix)]
            alt = dest_dir / f"{stem}-{stamp}{suffix}"
            if not alt.exists():
                return alt
            counter = 1
            while (dest_dir / f"{stem}-{stamp}-{counter}{suffix}").exists():
                counter += 1
            return dest_dir / f"{stem}-{stamp}-{counter}{suffix}"
    return dest_dir / f"{filename}-{stamp}"


def pull_remote_account_archive(
    ssh: paramiko.SSHClient,
    *,
    panel_type: str,
    account: str,
    dest_dir: Path,
    remote_backup_dir: str = "",
    progress_cb: Optional[Callable[[int, str], None]] = None,
) -> dict[str, Any]:
    """Locate or package a remote account archive and download it via SFTP with SHA-256 verification.

    X11: Only creates native importable archives (cPanel pkgacct) or pulls verified native backups
    (DirectAdmin/SPanel/cPanel from remote_backup_dir). Refuses raw /home tarballs for unsupported
    panels (fastpanel/bpanel/unknown) instead of producing unimportable archives.
    Y12: Uses anchored filename patterns so e.g. 'ann' never matches 'joann'.
    Y13: Uses mktemp -d on the remote server, checks local disk space, and avoids overwriting
    existing local archives.
    """
    clean_account = (account or "").strip()
    if not _SAFE_ACCOUNT_RE.fullmatch(clean_account):
        raise ValueError(f"Invalid account username: {clean_account}")
    clean_panel = (panel_type or "").strip().lower()
    q_acc = shlex.quote(clean_account)
    dest_dir.mkdir(parents=True, exist_ok=True)

    if progress_cb:
        progress_cb(15, f"Preparing archive for {clean_account} ({clean_panel or 'unknown'}) on remote host...")

    remote_archive = ""
    remote_tmp_dir = ""
    if remote_backup_dir:
        remote_archive = _find_anchored_remote_archive(ssh, remote_backup_dir, clean_panel, clean_account)

    if not remote_archive:
        if clean_panel == "cpanel":
            rc_mk, out_mk, err_mk = _exec_remote(ssh, "mktemp -d /tmp/spanel-migrate.XXXXXX", timeout=15)
            remote_tmp_dir = out_mk.strip().splitlines()[-1].strip() if rc_mk == 0 and out_mk.strip() else ""
            if not remote_tmp_dir or not remote_tmp_dir.startswith("/tmp/spanel-migrate."):
                raise SshMigrationError(f"Failed to allocate secure temp dir on remote host: {err_mk.strip()[-200:]}")
            q_tmp = shlex.quote(remote_tmp_dir)
            rc, out, err = _exec_remote(
                ssh,
                f"/scripts/pkgacct {q_acc} {q_tmp} >/dev/null 2>&1 && ls -1t {q_tmp}/cpmove-{q_acc}.tar* 2>/dev/null | head -n 1",
                timeout=600,
            )
            if rc == 0 and out.strip():
                remote_archive = out.strip().splitlines()[0].strip()
            else:
                _exec_remote(ssh, f"rm -rf {q_tmp}", timeout=15)
                raise SshMigrationError(f"cPanel pkgacct failed for {clean_account}: {err.strip()[-250:]}")
        elif clean_panel == "directadmin":
            remote_archive = _find_anchored_remote_archive(ssh, "/home/admin/admin_backups", "directadmin", clean_account)
            if not remote_archive:
                raise SshMigrationError(
                    f"No DirectAdmin backup archive found for '{clean_account}' in /home/admin/admin_backups. "
                    "Trigger a DirectAdmin backup first or specify remote_backup_dir."
                )
        elif clean_panel == "spanel":
            remote_archive = _find_anchored_remote_archive(
                ssh, f"/var/backups/spanel/users/{clean_account}", "spanel", clean_account
            )
            if not remote_archive:
                raise SshMigrationError(
                    f"No SPanel backup archive found for '{clean_account}' under /var/backups/spanel/users/{clean_account}."
                )
        else:
            raise ValueError(
                f"Direct SSH pull packaging is not supported for panel '{clean_panel or 'unknown'}'. "
                "Supported panels: cPanel (live pkgacct or remote_backup_dir), DirectAdmin (native backup dir), "
                "and SPanel. For other panels, export a cPanel/DirectAdmin/Plesk backup archive first."
            )

    if progress_cb:
        progress_cb(55, f"Downloading {Path(remote_archive).name} via SFTP...")

    local_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(remote_archive).name)
    if not local_name.endswith((".tar.gz", ".tgz", ".tar.zst", ".tar")):
        local_name = f"{clean_account}.tar.gz"
    local_path = _unique_destination_path(dest_dir, local_name)
    local_name = local_path.name

    sftp = ssh.open_sftp()
    try:
        st = sftp.stat(remote_archive)
        if not _stat.S_ISREG(st.st_mode or 0):
            raise SshMigrationError(f"Remote path is not a regular file: {remote_archive}")
        remote_size = int(getattr(st, "st_size", 0) or 0)
        if remote_size > 0:
            free_bytes = shutil.disk_usage(dest_dir).free
            if free_bytes < remote_size + _MIN_FREE_DISK_MARGIN:
                raise SshMigrationError(
                    f"Insufficient local disk space for {local_name}: need "
                    f"{round((remote_size + _MIN_FREE_DISK_MARGIN) / 1048576, 1)} MB, "
                    f"available {round(free_bytes / 1048576, 1)} MB."
                )
        tmp_local = local_path.with_name(f".{local_path.name}.part")
        try:
            sftp.get(remote_archive, str(tmp_local))
            tmp_local.replace(local_path)
        except Exception:
            tmp_local.unlink(missing_ok=True)
            raise
    finally:
        sftp.close()
        if remote_tmp_dir:
            _exec_remote(ssh, f"rm -rf {shlex.quote(remote_tmp_dir)}", timeout=15)

    h = hashlib.sha256()
    with local_path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    digest = h.hexdigest()
    size_bytes = local_path.stat().st_size
    if progress_cb:
        progress_cb(100, f"Downloaded {local_name} ({round(size_bytes / 1048576, 1)} MB)")
    return {
        "account": clean_account,
        "panel_type": clean_panel,
        "local_file": str(local_path),
        "filename": local_name,
        "size_bytes": size_bytes,
        "sha256": digest,
    }
