"""Sprint 4E context window budget

Revision ID: 0011_sprint4e_ctx_budget
Revises: 0010_sprint4d_context
Create Date: 2026-07-09

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011_sprint4e_ctx_budget"
down_revision: Union[str, None] = "0010_sprint4d_context"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("model_configs", sa.Column("context_window_tokens", sa.Integer(), nullable=True))
    op.add_column("model_configs", sa.Column("max_output_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("model_configs", "max_output_tokens")
    op.drop_column("model_configs", "context_window_tokens")
