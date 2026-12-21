"""Backfill brotli_enabled and fastcgi_cache_preset from existing Nginx vhosts (R26 X14)

Revision ID: backfill_website_perf_stack
Revises: website_php_security_columns
Create Date: 2026-12-21 02:40:00.000000
"""
import os
from pathlib import Path
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "backfill_website_perf_stack"
down_revision: Union[str, None] = "website_php_security_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BROTLI_MARKER = "# SPANEL BROTLI BEGIN"
_LARAVEL_BYPASS_MARKER = "# SPANEL LARAVEL CACHE BYPASS BEGIN"
_FASTCGI_MARKER = "# SPANEL FASTCGI CACHE BEGIN"


def _vhost_dir() -> Path:
    return Path(os.environ.get("SPANEL_NGINX_CONF_DIR", "/etc/nginx/conf.d"))


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("websites"):
        return

    existing = {c["name"] for c in inspector.get_columns("websites")}
    if {"brotli_enabled", "fastcgi_cache_preset"}.issubset(existing):
        with op.batch_alter_table("websites") as batch_op:
            batch_op.alter_column(
                "brotli_enabled",
                existing_type=sa.Boolean(),
                nullable=True,
                server_default=None,
            )
            batch_op.alter_column(
                "fastcgi_cache_preset",
                existing_type=sa.String(length=32),
                nullable=True,
                server_default=None,
            )

    websites_tbl = sa.table(
        "websites",
        sa.column("id", sa.Integer),
        sa.column("domain", sa.String),
        sa.column("brotli_enabled", sa.Boolean),
        sa.column("fastcgi_cache_enabled", sa.Boolean),
        sa.column("fastcgi_cache_preset", sa.String),
    )

    conf_dir = _vhost_dir()
    rows = bind.execute(
        sa.select(
            websites_tbl.c.id,
            websites_tbl.c.domain,
            websites_tbl.c.brotli_enabled,
            websites_tbl.c.fastcgi_cache_enabled,
            websites_tbl.c.fastcgi_cache_preset,
        )
    ).fetchall()

    for row in rows:
        site_id, domain, cur_brotli, cur_cache, cur_preset = row
        vhost_file = conf_dir / f"{domain}.conf"
        updates = {}
        try:
            content = vhost_file.read_text(encoding="utf-8", errors="ignore") if vhost_file.is_file() else None
        except OSError:
            content = None

        if content is not None:
            if _BROTLI_MARKER in content and not cur_brotli:
                updates["brotli_enabled"] = True
            if _LARAVEL_BYPASS_MARKER in content and cur_preset != "laravel":
                updates["fastcgi_cache_preset"] = "laravel"
            if _FASTCGI_MARKER in content and cur_cache is None:
                updates["fastcgi_cache_enabled"] = True
        else:
            # Vhost not readable during migration: reset server-default values to NULL
            # so nginx.rewrite_vhost inspects existing disk markers rather than wiping them.
            if cur_brotli is False:
                updates["brotli_enabled"] = None
            if cur_preset == "wordpress":
                updates["fastcgi_cache_preset"] = None

        if updates:
            bind.execute(
                websites_tbl.update().where(websites_tbl.c.id == site_id).values(**updates)
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("websites"):
        return
    existing = {c["name"] for c in inspector.get_columns("websites")}
    if {"brotli_enabled", "fastcgi_cache_preset"}.issubset(existing):
        websites_tbl = sa.table(
            "websites",
            sa.column("brotli_enabled", sa.Boolean),
            sa.column("fastcgi_cache_preset", sa.String),
        )
        bind.execute(
            websites_tbl.update().where(websites_tbl.c.brotli_enabled.is_(None)).values(brotli_enabled=False)
        )
        bind.execute(
            websites_tbl.update()
            .where(websites_tbl.c.fastcgi_cache_preset.is_(None))
            .values(fastcgi_cache_preset="wordpress")
        )
        with op.batch_alter_table("websites") as batch_op:
            batch_op.alter_column(
                "brotli_enabled",
                existing_type=sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
            batch_op.alter_column(
                "fastcgi_cache_preset",
                existing_type=sa.String(length=32),
                nullable=False,
                server_default="wordpress",
            )
