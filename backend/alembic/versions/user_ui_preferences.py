"""Add ui_preferences JSON column to users

Revision ID: user_ui_preferences
Revises: tasks_max_2048_once
Create Date: 2026-12-06 09:50:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "user_ui_preferences"
down_revision: Union[str, None] = "tasks_max_2048_once"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("users"):
        existing = {c["name"] for c in inspector.get_columns("users")}
        if "ui_preferences" not in existing:
            op.add_column(
                "users",
                sa.Column("ui_preferences", sa.Text(), nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("users"):
        existing = {c["name"] for c in inspector.get_columns("users")}
        if "ui_preferences" in existing:
            op.drop_column("users", "ui_preferences")
