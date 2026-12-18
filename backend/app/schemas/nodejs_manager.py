"""Pydantic request schemas for Node.js Manager API endpoints."""

from typing import Any, Dict, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class NodejsInstallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    website_id: int
    subpath: str = Field(default="", max_length=120)
    app_name: str = Field(default="Node.js Application", max_length=120)
    install_source: str = Field(default="template", max_length=24)  # template | git
    template: str = Field(default="express-api", max_length=40)
    node_major: str = Field(default="22", max_length=8)
    start_mode: str = Field(default="node", max_length=16)
    start_arg: str = Field(default="server.js", max_length=120)
    port: Optional[int] = Field(default=None)
    memory_mb: Optional[int] = Field(default=512)
    node_env: str = Field(default="production", max_length=24)
    db_mode: Literal["none", "new", "existing"] = "none"
    existing_database_id: Optional[int] = Field(default=None)
    git_repo: Optional[str] = Field(default=None, max_length=255)
    git_branch: str = Field(default="main", max_length=80)
    run_npm_install: bool = True
    harden_security: bool = True


class NodeVersionInstallRequest(BaseModel):
    node_major: str = Field(..., max_length=8)


class ProcessControlRequest(BaseModel):
    action: str = Field(..., max_length=32)  # start | stop | restart | configure
    node_major: Optional[str] = Field(default=None, max_length=8)
    start_mode: Optional[str] = Field(default=None, max_length=16)
    start_arg: Optional[str] = Field(default=None, max_length=120)
    port: Optional[int] = Field(default=None)
    memory_mb: Optional[int] = Field(default=None)
    node_env: Optional[str] = Field(default=None, max_length=24)


class NpmActionRequest(BaseModel):
    action: str = Field(..., max_length=32)
    package: Optional[str] = Field(default=None, max_length=128)
    dev: bool = False
    script: Optional[str] = Field(default=None, max_length=64)


class EnvUpdateRequest(BaseModel):
    mode: str = Field(default="structured", max_length=20)
    raw_content: Optional[str] = Field(default=None, max_length=65536)
    updates: Optional[Dict[str, Any]] = None
    restart_after_save: bool = True


class SecurityActionRequest(BaseModel):
    check_id: Optional[str] = Field(default=None, max_length=64)
    enabled: bool = True
    apply_all: bool = False


class NodejsPermissionsPolicyRequest(BaseModel):
    permissions_policy: Optional[str] = Field(default=None, max_length=2048)
    directives: Optional[Dict[str, str]] = None


class GitDeployRequest(BaseModel):
    git_repo: Optional[str] = Field(default=None, max_length=255)
    git_branch: str = Field(default="main", max_length=80)
    run_npm_install: bool = True
    build_script: Optional[str] = Field(default="", max_length=64)
    restart_process: bool = True


class WebhookConfigRequest(BaseModel):
    enabled: bool = True
    rotate_token: bool = False


class RemoveNodejsRequest(BaseModel):
    delete_files: bool = False
    drop_database: bool = False
