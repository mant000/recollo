"""Drop unsafe B-tree indexes on long chunk text fields.

Revision ID: 0016_drop_chunk_text_btree
Revises: 0015_model_config_input_limit
Create Date: 2026-07-21

"""
from typing import Sequence
from typing import Union

from alembic import op


revision: str = "0016_drop_chunk_text_btree"
down_revision: Union[str, None] = "0015_model_config_input_limit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


BTREE_INDEXES = (
    "ix_chunks_title_path",
    "ix_chunks_content",
    "ix_chunks_normalized_content",
    "ix_chunks_search_text",
)


def upgrade() -> None:
    for index_name in BTREE_INDEXES:
        op.execute(f'DROP INDEX IF EXISTS "{index_name}"')


def downgrade() -> None:
    op.create_index("ix_chunks_title_path", "chunks", ["title_path"])
    op.create_index("ix_chunks_content", "chunks", ["content"])
    op.create_index("ix_chunks_normalized_content", "chunks", ["normalized_content"])
    op.create_index("ix_chunks_search_text", "chunks", ["search_text"])
