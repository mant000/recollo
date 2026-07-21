"""Add model API protocol

Revision ID: 0014_model_api_protocol
Revises: 0013_model_config_temperature
Create Date: 2026-07-20

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014_model_api_protocol"
down_revision: Union[str, None] = "0013_model_config_temperature"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "model_configs",
        sa.Column("api_protocol", sa.String(length=30), nullable=False, server_default="chat_completions"),
    )


def downgrade() -> None:
    op.drop_column("model_configs", "api_protocol")
