"""Sprint 5 folder document intelligence

Revision ID: 0012_sprint5_folder_doc_intel
Revises: 0011_sprint4e_ctx_budget
Create Date: 2026-07-15

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0012_sprint5_folder_doc_intel"
down_revision: Union[str, None] = "0011_sprint4e_ctx_budget"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "folder_document_intelligence_cards",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("folder_node_id", sa.String(length=36), nullable=False),
        sa.Column("folder_scope_block_id", sa.String(length=36), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("card_markdown", sa.Text(), nullable=True),
        sa.Column("manifest", sa.JSON(), nullable=True),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("source_file_ids", sa.JSON(), nullable=True),
        sa.Column("source_card_ids", sa.JSON(), nullable=True),
        sa.Column("version_hash", sa.String(length=128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["folder_node_id"], ["folder_nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["folder_scope_block_id"], ["folder_scope_blocks.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_folder_document_intelligence_cards_folder_node_id",
        "folder_document_intelligence_cards",
        ["folder_node_id"],
        unique=True,
    )
    op.create_index(
        "ix_folder_document_intelligence_cards_folder_scope_block_id",
        "folder_document_intelligence_cards",
        ["folder_scope_block_id"],
    )
    op.create_index(
        "ix_folder_document_intelligence_cards_status",
        "folder_document_intelligence_cards",
        ["status"],
    )
    op.create_index(
        "ix_folder_document_intelligence_cards_version_hash",
        "folder_document_intelligence_cards",
        ["version_hash"],
    )
    op.create_index(
        "ix_folder_document_intelligence_cards_created_at",
        "folder_document_intelligence_cards",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_folder_document_intelligence_cards_created_at", table_name="folder_document_intelligence_cards")
    op.drop_index("ix_folder_document_intelligence_cards_version_hash", table_name="folder_document_intelligence_cards")
    op.drop_index("ix_folder_document_intelligence_cards_status", table_name="folder_document_intelligence_cards")
    op.drop_index("ix_folder_document_intelligence_cards_folder_scope_block_id", table_name="folder_document_intelligence_cards")
    op.drop_index("ix_folder_document_intelligence_cards_folder_node_id", table_name="folder_document_intelligence_cards")
    op.drop_table("folder_document_intelligence_cards")
