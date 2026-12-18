"""Unified Background Jobs API endpoints (PR-09 / Round 25 V14 & P3 #8)."""

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_current_user
from app.core.permissions import is_admin_role
from app.models.entities import User
from app.services import job_queue

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("")
def list_background_jobs(
    limit: int = Query(default=30, ge=1, le=100),
    current_user: User = Depends(get_current_user),
):
    is_admin = is_admin_role(current_user.role)
    job_queue.reconcile_active_malware_jobs()
    return job_queue.list_jobs(current_user.id, is_admin=is_admin, limit=limit)


@router.get("/{job_id}")
def get_background_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
):
    is_admin = is_admin_role(current_user.role)
    if job_id.startswith("mlw-"):
        job_queue.reconcile_active_malware_jobs()
    job = job_queue.get_job(job_id, current_user.id, is_admin=is_admin)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.delete("/{job_id}")
def dismiss_background_job(
    job_id: str,
    current_user: User = Depends(get_current_user),
):
    is_admin = is_admin_role(current_user.role)
    if job_id.startswith("mlw-"):
        job_queue.reconcile_active_malware_jobs()
    outcome = job_queue.dismiss_job(job_id, current_user.id, is_admin=is_admin)
    if outcome == "not_found":
        raise HTTPException(status_code=404, detail="Job not found")
    if outcome == "running":
        raise HTTPException(status_code=409, detail="Cannot dismiss a running job")
    return {"status": "deleted", "id": job_id}
