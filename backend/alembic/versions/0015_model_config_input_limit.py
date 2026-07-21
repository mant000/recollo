"""Add per-request model input limit.

Revision ID: 0015_model_config_input_limit
Revises: 0014_model_api_protocol
Create Date: 2026-07-20

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op


revision: str = "0015_model_config_input_limit"
down_revision: Union[str, None] = "0014_model_api_protocol"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("model_configs", sa.Column("max_input_tokens_per_request", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("model_configs", "max_input_tokens_per_request")
