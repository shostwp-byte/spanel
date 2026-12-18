"""Pydantic request schemas for WordPress Manager API endpoints."""

from typing import List, Optional
from pydantic import BaseModel, Field


class WpInstallPayload(BaseModel):
    website_id: Optional[int] = None
    domain: Optional[str] = None
    subpath: str = ""
    site_title: str = "My WordPress Website"
    site_description: str = "Powered by SPanel WordPress Manager"
    language: str = "vi"
    php_version: str = "8.4"
    admin_user: str = "wpmanager"
    admin_password: str = ""
    admin_email: str = ""
    db_mode: str = "auto"  # "auto" or "existing"
    database_id: Optional[int] = Field(default=None, ge=1)
    db_name: str = ""
    db_user: str = ""
    db_password: str = ""
    table_prefix: str = "wp_sp_"
    starter_set: str = "none"
    auto_ssl_redirect: bool = True


class WpGeneralUpdatePayload(BaseModel):
    site_title: Optional[str] = None
    site_description: Optional[str] = None
    php_version: Optional[str] = None
    admin_user: Optional[str] = None
    admin_email: Optional[str] = None
    admin_password: Optional[str] = None


class WpTogglesPayload(BaseModel):
    search_engine_indexing: Optional[bool] = None
    caching_enabled: Optional[bool] = None
    maintenance_mode: Optional[bool] = None
    maintenance_title: Optional[str] = None
    maintenance_message: Optional[str] = None
    maintenance_bg_url: Optional[str] = None
    maintenance_bg_preset: Optional[str] = None
    maintenance_bg_overlay: Optional[int] = None
    debugging: Optional[bool] = None
    debug_log: Optional[bool] = None
    debug_display: Optional[bool] = None
    password_protection: Optional[bool] = None
    basic_auth_user: Optional[str] = None
    basic_auth_password: Optional[str] = None
    disable_wp_cron: Optional[bool] = None
    cron_interval_minutes: Optional[int] = None


class WpPluginActionPayload(BaseModel):
    action: str  # activate, deactivate, toggle, update, update_all, delete, install
    slug: Optional[str] = None
    activate_after_install: bool = True


class WpThemeActionPayload(BaseModel):
    action: str  # activate, update, update_all, delete, install
    slug: Optional[str] = None
    activate_after_install: bool = False


class WpSecurityActionPayload(BaseModel):
    action: str = "secure"  # secure, revert, verify_checksums, reinstall_core
    check_ids: List[str] = Field(default_factory=list)
    new_admin_username: Optional[str] = None


class WpToolsActionPayload(BaseModel):
    action: str  # clear_cache, optimize_db, search_replace, update_core, update_config, clone, sync, create_snapshot, restore_snapshot, delete_snapshot
    search_from: Optional[str] = None
    replace_to: Optional[str] = None
    dry_run: bool = False
    wp_memory_limit: Optional[str] = None
    wp_max_memory_limit: Optional[str] = None
    wp_post_revisions: Optional[str] = None
    target_website_id: Optional[int] = None
    target_domain: Optional[str] = None
    target_subpath: str = ""
    sync_files: bool = True
    sync_database: bool = True
    snapshot_label: Optional[str] = None
    snapshot_id: Optional[str] = None


class WpPackageSetCreatePayload(BaseModel):
    name: str
    description: str = ""
    plugins: List[str] = Field(default_factory=list)
    themes: List[str] = Field(default_factory=list)


class WpApplySetPayload(BaseModel):
    set_id: str
    website_ids: List[int] = Field(default_factory=list)
