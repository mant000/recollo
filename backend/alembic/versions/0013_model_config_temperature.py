"""Add optional model temperature

Revision ID: 0013_model_config_temperature
Revises: 0012_sprint5_folder_doc_intel
Create Date: 2026-07-16

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013_model_config_temperature"
down_revision: Union[str, None] = "0012_sprint5_folder_doc_intel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("model_configs", sa.Column("temperature", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("model_configs", "temperature")
