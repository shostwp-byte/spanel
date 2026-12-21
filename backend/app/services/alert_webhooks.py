"""Operational alerts over webhooks: the watchdog, the maintenance window,
backup verification and the panel self-backup.

Email and Telegram (app.services.notifications) only work once the
Notifications addon is installed and set up, and the watchdog had no other
way to say a service was down. Two more destinations, neither needing the
addon:

- one chat webhook URL - Slack and anything that speaks its incoming-webhook
  format (Mattermost, Rocket.Chat), Discord, or a generic JSON body. The URL
  is the credential for these services, so it is stored encrypted and the
  page only ever sees its host;
- the panel's outbound webhook endpoints that belong to administrators
  (Resellers > Webhooks), signed with their secret like every other event.

`alert()` never raises: an alert must not break the thing it is about. A
repeated alert (a service still down at the next 2-minute check) is held
back for `cooldown_minutes`.
"""
from __future__ import annotations

from contextlib import contextmanager
import ipaddress
import json
import logging
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows dev host
    fcntl = None  # type: ignore[assignment]

from app.core import secrets as secret_box

logger = logging.getLogger("spanel.alerts")
_config_thread_lock = threading.Lock()

DATA_DIR = Path(os.environ.get("SPANEL_DATA_DIR") or os.environ.get("spanel_DATA_DIR") or "/var/lib/spanel")
CONFIG_FILE = DATA_DIR / "alert-webhooks.json"
FORMATS = ("slack", "discord", "generic")
EVENTS = (
    "service_down",
    "service_recovered",
    "maintenance_job_failed",
    "backup_verify_failed",
    "panel_dr_failed",
    "panel_db_restored",
    # PR-12 proactive operational alert events
    "disk_usage_high",
    "ssl_expiring_soon",
    "malware_detected",
    "brute_force_spike",
    "backup_failed",
)
DEFAULT_THRESHOLDS = {
    "disk_warn_percent": 85,
    "disk_crit_percent": 95,
    "ssl_expiry_days": 14,
    "brute_force_bans_per_hour": 20,
}
MAX_HISTORY = 50
DEFAULTS = {
    "enabled": False,
    "url_enc": "",
    "url_host": "",
    "format": "slack",
    "endpoints_enabled": True,
    "events": list(EVENTS),
    "cooldown_minutes": 30,
    "thresholds": dict(DEFAULT_THRESHOLDS),
    "sent": {},
    "history": [],
}
TIMEOUT = 8


def load_config() -> dict:
    try:
        stored = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    config = json.loads(json.dumps(DEFAULTS))
    if isinstance(stored, dict):
        config.update({k: v for k, v in stored.items() if k in DEFAULTS})
    return config


def _write(config: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", encoding="utf-8", dir=str(DATA_DIR), delete=False) as tmp:
        json.dump(config, tmp, indent=2, sort_keys=True)
        tmp.write("\n")
        path = Path(tmp.name)
    os.chmod(path, 0o600)
    path.replace(CONFIG_FILE)


@contextmanager
def _config_file_lock():
    """Serialize read-modify-write of alert-webhooks.json across threads & workers."""
    with _config_thread_lock:
        if fcntl is None:
            yield
            return
        lock_path = CONFIG_FILE.with_suffix(".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+", encoding="utf-8") as lock_fh:
            fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_UN)


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return bool(
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _ensure_public_host(hostname: str) -> None:
    low = (hostname or "").strip().lower().rstrip(".")
    if not low or low == "localhost" or low.endswith(".local") or low.endswith(".internal"):
        raise ValueError("Webhook URL must not target local or internal hosts")
    if _is_blocked_ip(low):
        raise ValueError("Webhook URL must not target private or loopback IP addresses")


def validate_url(raw: str) -> str:
    """An https URL with a public host and nothing that would leak or surprise:
    no credentials in it, no control characters, no private/loopback literals, a sane length."""
    url = (raw or "").strip()
    if len(url) > 500 or any(ord(ch) < 33 for ch in url):
        raise ValueError("The webhook URL is not valid")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("The webhook URL must start with https://")
    if parsed.username or parsed.password:
        raise ValueError("Put no user name or password in the webhook URL")
    _ensure_public_host(parsed.hostname)
    return url


def _normalize_thresholds(raw: Optional[dict]) -> dict[str, int]:
    merged = dict(DEFAULT_THRESHOLDS)
    if isinstance(raw, dict):
        if "disk_warn_percent" in raw and raw["disk_warn_percent"] is not None:
            merged["disk_warn_percent"] = max(50, min(98, int(raw["disk_warn_percent"])))
        if "disk_crit_percent" in raw and raw["disk_crit_percent"] is not None:
            merged["disk_crit_percent"] = max(60, min(99, int(raw["disk_crit_percent"])))
        if "ssl_expiry_days" in raw and raw["ssl_expiry_days"] is not None:
            merged["ssl_expiry_days"] = max(1, min(60, int(raw["ssl_expiry_days"])))
        if "brute_force_bans_per_hour" in raw and raw["brute_force_bans_per_hour"] is not None:
            merged["brute_force_bans_per_hour"] = max(5, min(1000, int(raw["brute_force_bans_per_hour"])))
    if merged["disk_crit_percent"] <= merged["disk_warn_percent"]:
        merged["disk_crit_percent"] = min(99, merged["disk_warn_percent"] + 5)
    return merged


def public_config(config: Optional[dict] = None) -> dict:
    config = config or load_config()
    history = config.get("history") if isinstance(config.get("history"), list) else []
    return {
        "enabled": bool(config["enabled"]),
        "url_set": bool(config["url_enc"]),
        "url_host": config.get("url_host", ""),
        "format": config["format"],
        "endpoints_enabled": bool(config["endpoints_enabled"]),
        "events": [e for e in config["events"] if e in EVENTS],
        "all_events": list(EVENTS),
        "cooldown_minutes": int(config["cooldown_minutes"]),
        "thresholds": _normalize_thresholds(config.get("thresholds")),
        "history": history[:MAX_HISTORY],
    }


def get_history(limit: int = MAX_HISTORY) -> list[dict]:
    config = load_config()
    history = config.get("history") if isinstance(config.get("history"), list) else []
    return history[: max(1, min(MAX_HISTORY, int(limit or MAX_HISTORY)))]


def _append_history(config: dict, *, event: str, title: str, delivered: int, status: str, dedupe_key: Optional[str] = None) -> None:
    history = list(config.get("history") or [])
    history.insert(
        0,
        {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            "title": str(title)[:200],
            "delivered": int(delivered),
            "status": status,
            "dedupe_key": dedupe_key or "",
        },
    )
    config["history"] = history[:MAX_HISTORY]


def save_config(changes: dict) -> dict:
    with _config_file_lock():
        config = load_config()
        if changes.get("url"):
            url = validate_url(changes["url"])
            config["url_enc"] = secret_box.encrypt(url)
            config["url_host"] = urllib.parse.urlsplit(url).hostname or ""
        if changes.get("clear_url"):
            config["url_enc"], config["url_host"] = "", ""
        if changes.get("format") is not None:
            if changes["format"] not in FORMATS:
                raise ValueError("Format must be slack, discord or generic")
            config["format"] = changes["format"]
        for key in ("enabled", "endpoints_enabled"):
            if changes.get(key) is not None:
                config[key] = bool(changes[key])
        if changes.get("events") is not None:
            config["events"] = [e for e in EVENTS if e in changes["events"]]
        if changes.get("cooldown_minutes") is not None:
            config["cooldown_minutes"] = max(0, min(1440, int(changes["cooldown_minutes"])))
        if changes.get("thresholds") is not None:
            merged = dict(config.get("thresholds") or DEFAULT_THRESHOLDS)
            merged.update(changes["thresholds"] or {})
            config["thresholds"] = _normalize_thresholds(merged)
        _write(config)
        return public_config(config)


def chat_payload(fmt: str, event: str, title: str, text: str, data: dict, host: str) -> dict:
    """The body for one chat webhook format."""
    line = f"[{host}] {title}"
    if fmt == "discord":
        return {"content": f"**{line}**\n{text}"[:1900], "allowed_mentions": {"parse": []}}
    if fmt == "slack":
        return {"text": f"*{line}*\n{text}"[:3500]}
    return {"event": event, "title": title, "text": text, "server": host, "data": data,
            "timestamp": datetime.now(timezone.utc).isoformat()}


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            "Redirects are disabled for alert webhooks",
            headers,
            fp,
        )


def _post_json(url: str, payload: dict) -> int:
    safe_url = validate_url(url)
    parsed = urllib.parse.urlsplit(safe_url)
    host = parsed.hostname or ""
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        for _fam, _type, _proto, _canon, sockaddr in infos:
            if sockaddr and _is_blocked_ip(str(sockaddr[0])):
                raise ValueError("Webhook target resolves to a private or loopback IP address")
    except socket.gaierror:
        pass
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(safe_url, data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "SPanel-Alerts/1.0"})
    opener = urllib.request.build_opener(_NoRedirectHandler)
    with opener.open(request, timeout=TIMEOUT) as response:
        return int(getattr(response, "status", 200) or 200)


def _server_label() -> str:
    try:
        from app.services.notifications import server_label

        return server_label()
    except Exception:  # noqa: BLE001
        import socket

        return socket.gethostname()


def _admin_endpoints(db) -> list:
    from app.core.permissions import is_admin_role
    from app.models.entities import User, WebhookEndpoint

    admin_ids = [u.id for u in db.query(User).filter(User.is_active.is_(True)).all() if is_admin_role(u.role)]
    if not admin_ids:
        return []
    return db.query(WebhookEndpoint).filter(WebhookEndpoint.user_id.in_(admin_ids),
                                            WebhookEndpoint.is_active.is_(True)).all()


def _endpoint_wants(endpoint, event: str) -> bool:
    wanted = [item.strip() for item in (endpoint.events or "*").split(",") if item.strip()]
    return "*" in wanted or event in wanted or f"ops.{event}" in wanted or "ops.*" in wanted


def alert(event: str, title: str, text: str, data: Optional[dict] = None, *,
          dedupe_key: Optional[str] = None, db=None) -> int:
    """Send one operational alert to the chat webhook and to administrators'
    outbound webhooks. Returns how many deliveries succeeded."""
    try:
        config = load_config()
        if event not in EVENTS or event not in config["events"]:
            return 0
        now = time.time()
        cooldown = int(config["cooldown_minutes"]) * 60
        if dedupe_key and cooldown and now - float(config["sent"].get(dedupe_key) or 0) < cooldown:
            return 0
        host = _server_label()
        data = dict(data or {})
        sent = 0
        if config["enabled"] and config["url_enc"]:
            try:
                status = _post_json(secret_box.decrypt(config["url_enc"]),
                                    chat_payload(config["format"], event, title, text, data, host))
                sent += 1 if 200 <= status < 300 else 0
            except (urllib.error.URLError, OSError, ValueError, RuntimeError) as exc:
                # Never the URL itself in a log line: it is the credential.
                logger.warning("chat webhook to %s failed: %s", config.get("url_host"), type(exc).__name__)
        if config["endpoints_enabled"]:
            sent += _send_to_endpoints(event, title, text, data, host, db)
        with _config_file_lock():
            fresh = load_config()
            if dedupe_key:
                # Retain malware_detected:<scan_id> keys for 30 days so unresolved scans do not re-alert daily (R26 Y4 / R25 P3 #3).
                fresh["sent"] = {
                    k: v
                    for k, v in (fresh.get("sent") or {}).items()
                    if now - float(v) < (30 * 86400 if str(k).startswith("malware_detected:") else 86400)
                }
                fresh["sent"][dedupe_key] = now
            _append_history(
                fresh,
                event=event,
                title=title,
                delivered=sent,
                status="delivered" if sent > 0 else "no_target",
                dedupe_key=dedupe_key,
            )
            _write(fresh)
        return sent
    except Exception as exc:  # noqa: BLE001 - see the docstring
        logger.warning("alert %s not sent: %s", event, exc)
        return 0


def _send_to_endpoints(event: str, title: str, text: str, data: dict, host: str, db=None) -> int:
    from app.services import webhooks

    own_session = db is None
    if own_session:
        from app.core.database import SessionLocal

        db = SessionLocal()
    sent = 0
    try:
        payload = {"event": f"ops.{event}", "title": title, "detail": text, "server": host, "data": data,
                   "timestamp": datetime.now(timezone.utc).isoformat()}
        for endpoint in _admin_endpoints(db):
            if not _endpoint_wants(endpoint, event):
                continue
            result = webhooks.send_webhook_sync(endpoint.url, endpoint.secret, payload,
                                                webhook_id=endpoint.id, user_id=endpoint.user_id)
            sent += 1 if result.get("status") == "success" else 0
    finally:
        if own_session:
            db.close()
    return sent


def send_test() -> dict:
    """A test message to the chat webhook; raises with what went wrong."""
    config = load_config()
    if not config["url_enc"]:
        raise ValueError("Set the webhook URL first")
    try:
        status = _post_json(secret_box.decrypt(config["url_enc"]),
                            chat_payload(config["format"], "test", "SPanel alert test",
                                         "If you can read this, watchdog alerts will arrive here.", {}, _server_label()))
    except urllib.error.HTTPError as exc:
        raise ValueError(f"The webhook answered HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError) as exc:
        raise ValueError(f"Could not reach {config.get('url_host')} ({type(exc).__name__})") from None
    if not 200 <= status < 300:
        raise ValueError(f"The webhook answered HTTP {status}")
    with _config_file_lock():
        fresh = load_config()
        _append_history(fresh, event="test", title="SPanel alert test", delivered=1, status="delivered")
        _write(fresh)
    return {"ok": True, "status": status}


def evaluate_proactive_thresholds(
    *,
    disk_percent: Optional[float] = None,
    expiring_ssl_domains: Optional[list[dict]] = None,
    malware_infected: int = 0,
    malware_scan_id: Optional[str] = None,
    brute_force_bans: int = 0,
    backup_failed_label: Optional[str] = None,
    db=None,
) -> list[str]:
    """Evaluate configured proactive thresholds and fire cooldown-protected alerts.

    Never raises so watchdog/background loops remain resilient.
    Returns list of triggered event names.
    """
    triggered: list[str] = []
    try:
        config = load_config()
        th = _normalize_thresholds(config.get("thresholds"))

        if disk_percent is not None:
            pct = float(disk_percent)
            if pct >= th["disk_crit_percent"]:
                alert(
                    "disk_usage_high",
                    f"CRITICAL: Disk usage at {pct:.1f}%",
                    f"Server disk usage reached {pct:.1f}% (critical threshold: {th['disk_crit_percent']}%).",
                    {"disk_percent": pct, "severity": "critical"},
                    dedupe_key="disk_usage_critical",
                    db=db,
                )
                triggered.append("disk_usage_high")
            elif pct >= th["disk_warn_percent"]:
                alert(
                    "disk_usage_high",
                    f"Warning: Disk usage at {pct:.1f}%",
                    f"Server disk usage reached {pct:.1f}% (warning threshold: {th['disk_warn_percent']}%).",
                    {"disk_percent": pct, "severity": "warning"},
                    dedupe_key="disk_usage_warning",
                    db=db,
                )
                triggered.append("disk_usage_high")

        for item in (expiring_ssl_domains or []):
            days = int(item.get("days_remaining", 999))
            domain = str(item.get("domain") or "").strip()
            if domain and days <= th["ssl_expiry_days"]:
                alert(
                    "ssl_expiring_soon",
                    f"SSL expiring soon: {domain} ({days}d left)",
                    f"Certificate for {domain} expires in {days} day(s) (threshold: {th['ssl_expiry_days']} days).",
                    {"domain": domain, "days_remaining": days},
                    dedupe_key=f"ssl_expiring:{domain}",
                    db=db,
                )
                triggered.append("ssl_expiring_soon")

        if int(malware_infected or 0) > 0:
            count = int(malware_infected)
            scan_key = f"malware_detected:{malware_scan_id}" if malware_scan_id else "malware_detected"
            # Avoid repeating the same scan alert every cooldown window when scan_id is unchanged
            sent_map = config.get("sent") or {}
            if not (malware_scan_id and scan_key in sent_map):
                alert(
                    "malware_detected",
                    f"Malware detected: {count} infected file(s)",
                    f"ClamAV/YARA scanner detected {count} malicious file(s). Inspect Malware Scanner immediately.",
                    {"infected_count": count, "scan_id": malware_scan_id or ""},
                    dedupe_key=scan_key,
                    db=db,
                )
                triggered.append("malware_detected")

        if int(brute_force_bans or 0) >= th["brute_force_bans_per_hour"]:
            bans = int(brute_force_bans)
            alert(
                "brute_force_spike",
                f"Brute-force spike: {bans} active IP bans",
                f"Fail2ban currently holds {bans} active banned IP(s) (threshold: {th['brute_force_bans_per_hour']}).",
                {"bans": bans},
                dedupe_key="brute_force_spike",
                db=db,
            )
            triggered.append("brute_force_spike")

        if backup_failed_label:
            alert(
                "backup_failed",
                f"Backup failed: {backup_failed_label}",
                f"Scheduled or remote backup job '{backup_failed_label}' failed.",
                {"target": backup_failed_label},
                dedupe_key=f"backup_failed:{backup_failed_label}",
                db=db,
            )
            triggered.append("backup_failed")
    except Exception:  # noqa: BLE001
        logger.debug("Proactive alert evaluation error", exc_info=True)
    return triggered
