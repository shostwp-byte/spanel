"""Add php_open_basedir_enabled and php_disabled_functions columns to websites

Revision ID: website_php_security_columns
Revises: website_perf_stack_columns
Create Date: 2026-12-18 15:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "website_php_security_columns"
down_revision: Union[str, None] = "website_perf_stack_columns"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("websites"):
        existing = {c["name"] for c in inspector.get_columns("websites")}
        if "php_open_basedir_enabled" not in existing:
            op.add_column(
                "websites",
                sa.Column("php_open_basedir_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            )
        if "php_disabled_functions" not in existing:
            op.add_column(
                "websites",
                sa.Column("php_disabled_functions", sa.Text(), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("websites"):
        existing = {c["name"] for c in inspector.get_columns("websites")}
        for col in ("php_disabled_functions", "php_open_basedir_enabled"):
            if col in existing:
                op.drop_column("websites", col)
