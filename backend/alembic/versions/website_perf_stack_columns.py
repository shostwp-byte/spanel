"""Add brotli_enabled, fastcgi_cache_enabled, fastcgi_cache_preset columns to websites

Revision ID: website_perf_stack_columns
Revises: user_ui_preferences
Create Date: 2026-12-18 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "website_perf_stack_columns"
down_revision: Union[str, None] = "user_ui_preferences"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("websites"):
        existing = {c["name"] for c in inspector.get_columns("websites")}
        if "brotli_enabled" not in existing:
            op.add_column(
                "websites",
                sa.Column("brotli_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            )
        if "fastcgi_cache_enabled" not in existing:
            op.add_column(
                "websites",
                sa.Column("fastcgi_cache_enabled", sa.Boolean(), nullable=True),
            )
        if "fastcgi_cache_preset" not in existing:
            op.add_column(
                "websites",
                sa.Column("fastcgi_cache_preset", sa.String(length=32), nullable=False, server_default="wordpress"),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("websites"):
        existing = {c["name"] for c in inspector.get_columns("websites")}
        for col in ("fastcgi_cache_preset", "fastcgi_cache_enabled", "brotli_enabled"):
            if col in existing:
                op.drop_column("websites", col)
