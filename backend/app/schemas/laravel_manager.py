"""Pydantic request schemas for Laravel Manager API endpoints."""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class LaravelInstallPayload(BaseModel):
    website_id: Optional[int] = None
    domain: Optional[str] = None
    subpath: str = ""
    app_name: str = "My Laravel Project"
    laravel_version: str = "11.x"
    php_version: str = "8.3"
    install_source: str = "composer"  # "composer" or "git"
    git_repo: str = ""
    git_branch: str = "main"
    db_mode: str = "auto"  # "auto" or "existing"
    database_id: Optional[int] = Field(default=None, ge=1)
    db_name: str = ""
    db_user: str = ""
    db_password: str = ""
    cache_driver: str = "file"
    queue_connection: str = "database"
    session_driver: str = "file"
    enable_scheduler: bool = True
    enable_queue_worker: bool = True
    queue_workers: int = Field(default=2, ge=1, le=8)


class LaravelArtisanPayload(BaseModel):
    command: str
    maintenance_secret: Optional[str] = None


class LaravelQueuePayload(BaseModel):
    action: str = "toggle"  # start, stop, restart, toggle, update_config, retry_failed, flush_failed
    enabled: Optional[bool] = None
    workers: Optional[int] = Field(default=None, ge=1, le=8)
    queue: Optional[str] = None
    tries: Optional[int] = Field(default=None, ge=1, le=10)
    timeout: Optional[int] = Field(default=None, ge=15, le=3600)
    memory: Optional[int] = Field(default=None, ge=64, le=1024)


class LaravelSchedulerPayload(BaseModel):
    enabled: bool = True


class LaravelEnvUpdatePayload(BaseModel):
    raw_env: Optional[str] = None
    variables: Optional[Dict[str, Any]] = None
    app_name: Optional[str] = None
    app_env: Optional[str] = None
    app_debug: Optional[bool] = None
    app_url: Optional[str] = None
    cache_driver: Optional[str] = None
    queue_connection: Optional[str] = None
    session_driver: Optional[str] = None
    db_host: Optional[str] = None
    db_port: Optional[str] = None
    db_name: Optional[str] = None
    db_user: Optional[str] = None
    db_password: Optional[str] = None
    redis_host: Optional[str] = None
    redis_port: Optional[str] = None
    mail_mailer: Optional[str] = None
    mail_host: Optional[str] = None
    mail_port: Optional[str] = None
    mail_username: Optional[str] = None
    mail_password: Optional[str] = None
    mail_encryption: Optional[str] = None
    mail_from_address: Optional[str] = None
    php_version: Optional[str] = None


class LaravelComposerPayload(BaseModel):
    action: str  # install, update, dump_autoload, require, remove, git_pull
    package: Optional[str] = None
    dev: bool = False
    git_repo: Optional[str] = None
    git_branch: Optional[str] = None


class LaravelSecurityPayload(BaseModel):
    action: str = "secure"  # secure, revert, fix_permissions, fix_docroot
    check_ids: List[str] = Field(default_factory=list)
