"""Sprint 4B Document Intelligence

Revision ID: 0007_sprint4b_doc_intel
Revises: 0006_sprint4a_llm_foundation
Create Date: 2026-07-09

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007_sprint4b_doc_intel"
down_revision: Union[str, None] = "0006_sprint4a_llm_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "document_intelligence_cards",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("file_id", sa.String(length=36), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file_document_id", sa.String(length=36), sa.ForeignKey("file_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("folder_scope_block_id", sa.String(length=36), sa.ForeignKey("folder_scope_blocks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("model_config_id", sa.String(length=36), sa.ForeignKey("model_configs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("task_id", sa.String(length=36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("document_type", sa.String(length=100), nullable=True),
        sa.Column("topics", sa.JSON(), nullable=True),
        sa.Column("entities", sa.JSON(), nullable=True),
        sa.Column("time_range", sa.JSON(), nullable=True),
        sa.Column("possible_questions", sa.JSON(), nullable=True),
        sa.Column("high_value_sections", sa.JSON(), nullable=True),
        sa.Column("relationship_hints", sa.JSON(), nullable=True),
        sa.Column("authority_hint", sa.String(length=50), nullable=True),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=True),
        sa.Column("prompt_version", sa.Integer(), nullable=True),
        sa.Column("token_usage_id", sa.String(length=36), sa.ForeignKey("token_usage.id", ondelete="SET NULL"), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_document_intelligence_cards_file_id", "document_intelligence_cards", ["file_id"], unique=True)
    op.create_index("ix_document_intelligence_cards_file_document_id", "document_intelligence_cards", ["file_document_id"])
    op.create_index("ix_document_intelligence_cards_folder_scope_block_id", "document_intelligence_cards", ["folder_scope_block_id"])
    op.create_index("ix_document_intelligence_cards_model_config_id", "document_intelligence_cards", ["model_config_id"])
    op.create_index("ix_document_intelligence_cards_task_id", "document_intelligence_cards", ["task_id"])
    op.create_index("ix_document_intelligence_cards_status", "document_intelligence_cards", ["status"])
    op.create_index("ix_document_intelligence_cards_document_type", "document_intelligence_cards", ["document_type"])
    op.create_index("ix_document_intelligence_cards_authority_hint", "document_intelligence_cards", ["authority_hint"])
    op.create_index("ix_document_intelligence_cards_confidence", "document_intelligence_cards", ["confidence"])
    op.create_index("ix_document_intelligence_cards_token_usage_id", "document_intelligence_cards", ["token_usage_id"])
    op.create_index("ix_document_intelligence_cards_created_at", "document_intelligence_cards", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_document_intelligence_cards_created_at", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_token_usage_id", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_confidence", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_authority_hint", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_document_type", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_status", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_task_id", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_model_config_id", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_folder_scope_block_id", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_file_document_id", table_name="document_intelligence_cards")
    op.drop_index("ix_document_intelligence_cards_file_id", table_name="document_intelligence_cards")
    op.drop_table("document_intelligence_cards")
