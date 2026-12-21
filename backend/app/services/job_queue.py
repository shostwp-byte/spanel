"""Unified background job queue backed by Redis with safe in-memory fallback.

Provides a single lifecycle & live log stream for long-running panel operations
(backups, PHP installation, SSL issuance, panel imports, app deployments) so
requests do not hit HTTP timeouts and users retain task visibility across page
navigation or refreshes.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from app.core.config import settings

logger = logging.getLogger("spanel.jobs")

JOB_KEY_PREFIX = "spanel:job:"
JOB_DISMISSED_PREFIX = "spanel:job:dismissed:"
JOB_INDEX_KEY = "spanel:jobs:index"
JOB_USER_INDEX_PREFIX = "spanel:jobs:index:user:"
JOB_TTL_SECONDS = 86400  # 24 hours
JOB_DISMISSED_TTL_SECONDS = 7 * 86400
MAX_LOG_LINES = 200
MAX_RETAINED_JOBS = 200
MAX_RETAINED_JOBS_PER_OWNER = 100
MAX_TOTAL_MEM_JOBS = 2000
ACTIVE_STATUSES = frozenset({"queued", "running"})
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})


def _user_index_key(owner_id: int) -> str:
    return f"{JOB_USER_INDEX_PREFIX}{int(owner_id)}"


_lock = threading.RLock()
_mem_jobs: dict[str, dict[str, Any]] = {}
_dismissed_jobs: set[str] = set()
_executor: Optional[ThreadPoolExecutor] = None
_redis_client: Any = None
_redis_checked = False


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _get_executor() -> ThreadPoolExecutor:
    global _executor
    with _lock:
        if _executor is None:
            _executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="spanel-job")
        return _executor


def _get_redis():
    """Return a connected Redis client or None (automatic in-memory fallback)."""
    global _redis_client, _redis_checked
    if _redis_checked:
        return _redis_client
    with _lock:
        if _redis_checked:
            return _redis_client
        _redis_checked = True
        try:
            import redis  # type: ignore

            client = redis.Redis.from_url(
                settings.redis_url,
                decode_responses=True,
                socket_connect_timeout=1.0,
                socket_timeout=1.5,
            )
            client.ping()
            _redis_client = client
        except Exception:  # noqa: BLE001 - intentional graceful fallback
            _redis_client = None
        return _redis_client


def reset_for_tests(*, use_redis: bool = False) -> None:
    """Clear in-memory store and reset Redis probe state (tests only)."""
    global _redis_client, _redis_checked
    with _lock:
        _mem_jobs.clear()
        _dismissed_jobs.clear()
        _redis_client = None
        _redis_checked = not use_redis


def is_job_dismissed(job_id: str) -> bool:
    """Return True if a job was explicitly dismissed by the user (Y4)."""
    jid = str(job_id or "")
    if not jid:
        return False
    with _lock:
        if jid in _dismissed_jobs:
            return True
    client = _get_redis()
    if client is not None:
        try:
            if client.get(f"{JOB_DISMISSED_PREFIX}{jid}"):
                return True
        except Exception:  # noqa: BLE001
            pass
    return False


def reconcile_orphaned_jobs_on_startup() -> int:
    """Y5: Mark any non-external active jobs left over from a previous backend process as failed."""
    marked = 0
    now = _now_iso()
    for job in _load_all_raw():
        jid = str(job.get("id") or "")
        if job.get("status") not in ACTIVE_STATUSES:
            continue
        if jid.startswith(("mlw-", "bkp-", "ext-")):
            continue
        job["status"] = "failed"
        job["error"] = "Interrupted by backend restart"
        job["message"] = "Interrupted by backend restart"
        job["updated_at"] = now
        job["finished_at"] = now
        _save_job(job)
        marked += 1
    return marked


def _save_job(job: dict[str, Any]) -> None:
    job_id = job["id"]
    owner_id = int(job.get("owner_id") or 0)
    payload = json.dumps(job, ensure_ascii=False)
    with _lock:
        _mem_jobs[job_id] = json.loads(payload)
        # Per-owner retention cap so one noisy tenant can never evict another tenant's jobs.
        owner_jobs = [j for j in _mem_jobs.values() if int(j.get("owner_id") or 0) == owner_id]
        if len(owner_jobs) > MAX_RETAINED_JOBS_PER_OWNER:
            oldest_owner = sorted(owner_jobs, key=lambda j: j.get("created_at", ""))[:-MAX_RETAINED_JOBS_PER_OWNER]
            for stale in oldest_owner:
                if stale.get("status") in TERMINAL_STATUSES:
                    _mem_jobs.pop(stale["id"], None)
        if len(_mem_jobs) > MAX_TOTAL_MEM_JOBS:
            oldest = sorted(_mem_jobs.values(), key=lambda j: j.get("created_at", ""))[:-MAX_TOTAL_MEM_JOBS]
            for stale in oldest:
                if stale.get("status") in TERMINAL_STATUSES:
                    _mem_jobs.pop(stale["id"], None)
    client = _get_redis()
    if client is not None:
        try:
            now_ts = datetime.now(timezone.utc).timestamp()
            user_idx = _user_index_key(owner_id)
            pipe = client.pipeline()
            pipe.setex(f"{JOB_KEY_PREFIX}{job_id}", JOB_TTL_SECONDS, payload)
            pipe.zadd(JOB_INDEX_KEY, {job_id: now_ts})
            pipe.zremrangebyrank(JOB_INDEX_KEY, 0, -(MAX_RETAINED_JOBS + 1))
            pipe.zadd(user_idx, {job_id: now_ts})
            pipe.zremrangebyrank(user_idx, 0, -(MAX_RETAINED_JOBS_PER_OWNER + 1))
            pipe.expire(user_idx, JOB_TTL_SECONDS)
            pipe.execute()
        except Exception:  # noqa: BLE001
            logger.debug("Redis write failed for job %s; keeping in-memory copy", job_id)


def _load_job_raw(job_id: str) -> Optional[dict[str, Any]]:
    client = _get_redis()
    if client is not None:
        try:
            raw = client.get(f"{JOB_KEY_PREFIX}{job_id}")
            if raw:
                return json.loads(raw)
        except Exception:  # noqa: BLE001
            pass
    with _lock:
        job = _mem_jobs.get(job_id)
        return json.loads(json.dumps(job)) if job else None


def _load_all_raw() -> list[dict[str, Any]]:
    jobs_by_id: dict[str, dict[str, Any]] = {}
    with _lock:
        for jid, job in _mem_jobs.items():
            jobs_by_id[jid] = json.loads(json.dumps(job))
    client = _get_redis()
    if client is not None:
        try:
            ids = client.zrevrange(JOB_INDEX_KEY, 0, MAX_RETAINED_JOBS - 1)
            if ids:
                raws = client.mget([f"{JOB_KEY_PREFIX}{jid}" for jid in ids])
                for raw in raws:
                    if not raw:
                        continue
                    parsed = json.loads(raw)
                    jobs_by_id[parsed["id"]] = parsed
        except Exception:  # noqa: BLE001
            pass
    return sorted(jobs_by_id.values(), key=lambda j: j.get("created_at", ""), reverse=True)


def can_access_job(job: dict[str, Any], user_id: int, is_admin: bool) -> bool:
    if is_admin:
        return True
    return int(job.get("owner_id") or 0) == int(user_id)


class JobReporter:
    """Progress & live log handle passed to background job callables."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id

    def update(self, progress: Optional[int] = None, message: Optional[str] = None) -> None:
        job = _load_job_raw(self.job_id)
        if not job:
            return
        if progress is not None:
            job["progress"] = max(0, min(100, int(progress)))
        if message is not None:
            job["message"] = str(message)[:500]
        job["updated_at"] = _now_iso()
        _save_job(job)

    def log(self, line: str) -> None:
        text = str(line or "").rstrip()
        if not text:
            return
        job = _load_job_raw(self.job_id)
        if not job:
            return
        logs = list(job.get("logs") or [])
        logs.append(text[:1000])
        if len(logs) > MAX_LOG_LINES:
            logs = logs[-MAX_LOG_LINES:]
        job["logs"] = logs
        job["updated_at"] = _now_iso()
        _save_job(job)


def create_job(
    *,
    kind: str,
    title: str,
    owner_id: int,
    owner_username: str = "",
    message: str = "",
) -> dict[str, Any]:
    now = _now_iso()
    job = {
        "id": uuid.uuid4().hex[:16],
        "kind": (kind or "generic")[:40],
        "title": (title or "Background task")[:200],
        "owner_id": int(owner_id),
        "owner_username": (owner_username or "")[:64],
        "status": "queued",
        "progress": 0,
        "message": (message or "Queued")[:500],
        "logs": [],
        "error": "",
        "created_at": now,
        "updated_at": now,
        "finished_at": None,
    }
    _save_job(job)
    return job


def submit_job(
    *,
    kind: str,
    title: str,
    owner_id: int,
    owner_username: str,
    fn: Callable[[JobReporter], Any],
    message: str = "",
) -> dict[str, Any]:
    """Queue a callable on the shared worker pool and return its initial job record."""
    job = create_job(
        kind=kind,
        title=title,
        owner_id=owner_id,
        owner_username=owner_username,
        message=message,
    )
    job_id = job["id"]

    def _runner() -> None:
        reporter = JobReporter(job_id)
        current = _load_job_raw(job_id)
        if not current:
            return
        current["status"] = "running"
        current["updated_at"] = _now_iso()
        _save_job(current)
        try:
            result = fn(reporter)
            done = _load_job_raw(job_id) or current
            done["status"] = "succeeded"
            done["progress"] = 100
            if isinstance(result, str) and result.strip():
                done["message"] = result.strip()[:500]
            elif not done.get("message") or done.get("message") == "Queued":
                done["message"] = "Completed"
            now = _now_iso()
            done["updated_at"] = now
            done["finished_at"] = now
            _save_job(done)
        except Exception as exc:  # noqa: BLE001
            failed = _load_job_raw(job_id) or current
            failed["status"] = "failed"
            failed["error"] = str(exc)[:1000]
            failed["message"] = str(exc)[:500] or "Task failed"
            now = _now_iso()
            failed["updated_at"] = now
            failed["finished_at"] = now
            _save_job(failed)

    _get_executor().submit(_runner)
    return job


def _load_jobs_for_owner(owner_id: int) -> list[dict[str, Any]]:
    """Load jobs from the per-owner index so global job volume never hides a tenant's tasks."""
    target_uid = int(owner_id)
    jobs_by_id: dict[str, dict[str, Any]] = {}
    with _lock:
        for jid, job in _mem_jobs.items():
            if int(job.get("owner_id") or 0) == target_uid:
                jobs_by_id[jid] = json.loads(json.dumps(job))
    client = _get_redis()
    if client is not None:
        try:
            ids = client.zrevrange(_user_index_key(target_uid), 0, MAX_RETAINED_JOBS_PER_OWNER - 1)
            if ids:
                raws = client.mget([f"{JOB_KEY_PREFIX}{jid}" for jid in ids])
                for raw in raws:
                    if not raw:
                        continue
                    parsed = json.loads(raw)
                    if int(parsed.get("owner_id") or 0) == target_uid:
                        jobs_by_id[parsed["id"]] = parsed
        except Exception:  # noqa: BLE001
            pass
    return sorted(jobs_by_id.values(), key=lambda j: j.get("created_at", ""), reverse=True)


def list_jobs(user_id: int, is_admin: bool, limit: int = 50) -> dict[str, Any]:
    if is_admin:
        visible = _load_all_raw()
    else:
        visible = _load_jobs_for_owner(user_id)
    active_count = sum(1 for j in visible if j.get("status") in ACTIVE_STATUSES)
    sliced = visible[: max(1, min(int(limit), 100))]
    return {
        "jobs": sliced,
        "active_count": active_count,
    }


def get_job(job_id: str, user_id: int, is_admin: bool) -> Optional[dict[str, Any]]:
    job = _load_job_raw(job_id)
    if not job or not can_access_job(job, user_id, is_admin):
        return None
    return job


STALE_EXTERNAL_JOB_TTL_SECONDS = 1800


def _is_stale_active_job(job: dict[str, Any]) -> bool:
    """Return True if an active mirrored/external job has not been updated past TTL."""
    if job.get("status") not in ACTIVE_STATUSES:
        return False
    jid = str(job.get("id") or "")
    if not jid.startswith(("mlw-", "bkp-", "ext-")):
        return False
    raw_ts = job.get("updated_at") or job.get("created_at")
    if not raw_ts:
        return True
    try:
        ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age = (datetime.now(timezone.utc) - ts).total_seconds()
        return age >= STALE_EXTERNAL_JOB_TTL_SECONDS
    except ValueError:
        return True


def sync_malware_scan_record(scan_job: dict[str, Any], *, owner_id: int = 1, owner_username: str = "admin", db=None) -> Optional[dict[str, Any]]:
    """Mirror a malware scan job's live state into the unified Task Drawer and fire alert on completion."""
    if not isinstance(scan_job, dict):
        return None
    scan_id = str(scan_job.get("job_id") or scan_job.get("id") or "").strip()
    if not scan_id:
        return None
    job_id = f"mlw-{scan_id}"
    # Y4: Never resurrect a malware scan job that the admin already dismissed.
    if is_job_dismissed(job_id):
        return None
    existing = _load_job_raw(job_id)
    eff_owner_id = int(existing["owner_id"]) if existing and existing.get("owner_id") else int(owner_id)
    eff_owner_user = str(existing["owner_username"]) if existing and existing.get("owner_username") else str(owner_username)
    raw_status = str(scan_job.get("status") or "running").lower()
    infected = int(scan_job.get("infected") or 0)
    target = str(scan_job.get("target") or scan_job.get("scope") or "server")
    title = str(existing.get("title") if existing else f"Malware Scan ({target})")
    is_done = raw_status in {"done", "completed", "succeeded", "finished", "clean", "infected"}
    is_failed = raw_status in {"failed", "error", "cancelled", "canceled"}
    if is_failed:
        norm = "failed"
        progress = 100
    elif is_done:
        norm = "succeeded"
        progress = 100
    else:
        norm = "running"
        progress = 20
    msg = (
        f"Completed: {infected} infected file(s)"
        if is_done
        else (str(scan_job.get("error") or "Scan failed") if is_failed else f"Target: {target}")
    )
    synced = sync_external_job(
        job_id=job_id,
        kind="malware",
        title=title,
        owner_id=eff_owner_id,
        owner_username=eff_owner_user,
        status=norm,
        progress=progress,
        message=msg,
        error=str(scan_job.get("error") or "") if is_failed else "",
    )
    if is_done and infected > 0:
        try:
            from app.services import alert_webhooks

            alert_webhooks.evaluate_proactive_thresholds(
                malware_infected=infected,
                malware_scan_id=scan_id,
                db=db,
            )
        except Exception:  # noqa: BLE001
            pass
    return synced


def reconcile_active_malware_jobs() -> None:
    """Refresh any active `mlw-*` mirrored jobs from the malware scanner store (V14)."""
    active_mlw = [
        j for j in _load_all_raw()
        if str(j.get("id") or "").startswith("mlw-") and j.get("status") in ACTIVE_STATUSES
    ]
    if not active_mlw:
        return
    try:
        from app.services import panel_settings

        for item in active_mlw:
            scan_id = str(item["id"])[4:]
            try:
                live = panel_settings.get_malware_scan_job(scan_id)
            except Exception:
                live = None
            if isinstance(live, dict):
                sync_malware_scan_record(
                    live,
                    owner_id=int(item.get("owner_id") or 1),
                    owner_username=str(item.get("owner_username") or "admin"),
                )
            elif _is_stale_active_job(item):
                sync_external_job(
                    job_id=str(item["id"]),
                    kind="malware",
                    title=str(item.get("title") or "Malware Scan"),
                    owner_id=int(item.get("owner_id") or 1),
                    owner_username=str(item.get("owner_username") or "admin"),
                    status="failed",
                    progress=100,
                    message="Scan record expired or unavailable",
                    error="External malware scan job expired",
                )
    except Exception:  # noqa: BLE001
        pass


def dismiss_job(job_id: str, user_id: int, is_admin: bool) -> str:
    """Delete a finished (or stale external) job. Returns 'deleted', 'not_found', or 'running'."""
    job = _load_job_raw(job_id)
    if not job or not can_access_job(job, user_id, is_admin):
        return "not_found"
    if job.get("status") in ACTIVE_STATUSES and not _is_stale_active_job(job):
        return "running"
    owner_id = int(job.get("owner_id") or 0)
    with _lock:
        _mem_jobs.pop(job_id, None)
        _dismissed_jobs.add(job_id)
    client = _get_redis()
    if client is not None:
        try:
            pipe = client.pipeline()
            pipe.delete(f"{JOB_KEY_PREFIX}{job_id}")
            pipe.zrem(JOB_INDEX_KEY, job_id)
            pipe.zrem(_user_index_key(owner_id), job_id)
            pipe.setex(f"{JOB_DISMISSED_PREFIX}{job_id}", JOB_DISMISSED_TTL_SECONDS, "1")
            pipe.execute()
        except Exception:  # noqa: BLE001
            pass
    return "deleted"


def sync_external_job(
    *,
    job_id: str,
    kind: str,
    title: str,
    owner_id: int,
    owner_username: str = "",
    status: str = "queued",
    progress: int = 0,
    message: str = "",
    error: str = "",
    log_line: Optional[str] = None,
) -> dict[str, Any]:
    """Upsert/mirror an existing subsystem job (e.g. backup/malware) into the unified Task Drawer."""
    norm_status = {
        "done": "succeeded",
        "completed": "succeeded",
        "error": "failed",
    }.get(str(status or "queued").lower(), str(status or "queued").lower())
    if norm_status not in ("queued", "running", "succeeded", "failed"):
        norm_status = "running"

    now = _now_iso()
    existing = _load_job_raw(job_id)
    if existing is None:
        existing = {
            "id": str(job_id),
            "kind": str(kind),
            "title": str(title)[:200],
            "status": norm_status,
            "progress": max(0, min(100, int(progress))),
            "message": str(message)[:500],
            "logs": [],
            "error": str(error)[:1000],
            "owner_id": int(owner_id),
            "owner_username": str(owner_username or ""),
            "created_at": now,
            "updated_at": now,
            "started_at": now if norm_status == "running" else None,
            "finished_at": now if norm_status in TERMINAL_STATUSES else None,
        }
    else:
        existing["status"] = norm_status
        existing["progress"] = 100 if norm_status == "succeeded" else max(0, min(100, int(progress)))
        if message:
            existing["message"] = str(message)[:500]
        if error:
            existing["error"] = str(error)[:1000]
        existing["updated_at"] = now
        if norm_status == "running" and not existing.get("started_at"):
            existing["started_at"] = now
        if norm_status in TERMINAL_STATUSES:
            existing["finished_at"] = now
    if log_line:
        logs = list(existing.get("logs") or [])
        logs.append(str(log_line)[:500])
        existing["logs"] = logs[-MAX_LOG_LINES:]
    _save_job(existing)
    return existing


@contextmanager
def track_job(
    kind: str,
    title: str,
    *,
    owner_id: int,
    owner_username: str = "",
    start_message: str = "Running...",
    success_message: str = "Completed",
):
    """Context manager recording a synchronous long operation live in the unified Task Drawer."""
    job = create_job(kind=kind, title=title, owner_id=owner_id, owner_username=owner_username, message=start_message)
    job_id = job["id"]
    now = _now_iso()
    cur = _load_job_raw(job_id) or job
    cur["status"] = "running"
    cur["progress"] = 15
    cur["started_at"] = now
    cur["updated_at"] = now
    _save_job(cur)
    reporter = JobReporter(job_id)
    try:
        yield reporter
    except Exception as exc:  # noqa: BLE001
        failed = _load_job_raw(job_id) or cur
        failed["status"] = "failed"
        failed["error"] = str(getattr(exc, "detail", exc))[:1000]
        failed["message"] = failed["error"][:500] or "Task failed"
        fin = _now_iso()
        failed["updated_at"] = fin
        failed["finished_at"] = fin
        _save_job(failed)
        raise
    else:
        done = _load_job_raw(job_id) or cur
        done["status"] = "succeeded"
        done["progress"] = 100
        if not done.get("message") or done.get("message") == start_message:
            done["message"] = success_message
        fin = _now_iso()
        done["updated_at"] = fin
        done["finished_at"] = fin
        _save_job(done)
