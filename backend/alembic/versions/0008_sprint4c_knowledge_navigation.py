"""Sprint 4C Knowledge Navigation

Revision ID: 0008_sprint4c_nav
Revises: 0007_sprint4b_doc_intel
Create Date: 2026-07-09

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008_sprint4c_nav"
down_revision: Union[str, None] = "0007_sprint4b_doc_intel"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "retrieval_traces",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("api_token_id", sa.String(length=36), nullable=True),
        sa.Column("mcp_token_id", sa.String(length=36), nullable=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("normalized_query", sa.Text(), nullable=False),
        sa.Column("mode", sa.String(length=30), nullable=False),
        sa.Column("filters", sa.JSON(), nullable=True),
        sa.Column("query_understanding", sa.JSON(), nullable=True),
        sa.Column("folder_scope_refs", sa.JSON(), nullable=True),
        sa.Column("document_intelligence_refs", sa.JSON(), nullable=True),
        sa.Column("attention_hints", sa.JSON(), nullable=True),
        sa.Column("folder_scope_scores", sa.JSON(), nullable=True),
        sa.Column("document_index_scores", sa.JSON(), nullable=True),
        sa.Column("evidence_annotations", sa.JSON(), nullable=True),
        sa.Column("relationship_hints", sa.JSON(), nullable=True),
        sa.Column("initial_candidates", sa.JSON(), nullable=True),
        sa.Column("scoring_details", sa.JSON(), nullable=True),
        sa.Column("rerank_model", sa.String(length=100), nullable=True),
        sa.Column("rerank_result", sa.JSON(), nullable=True),
        sa.Column("included_documents", sa.JSON(), nullable=True),
        sa.Column("included_folders", sa.JSON(), nullable=True),
        sa.Column("highlighted_chunks", sa.JSON(), nullable=True),
        sa.Column("source_markers", sa.JSON(), nullable=True),
        sa.Column("filtered_files", sa.JSON(), nullable=True),
        sa.Column("filtered_chunks", sa.JSON(), nullable=True),
        sa.Column("conflicting_sources", sa.JSON(), nullable=True),
        sa.Column("insufficient_evidence", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("allow_model_supplement", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("model_supplement_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("assembly_mode", sa.String(length=30), nullable=True),
        sa.Column("context_budget", sa.JSON(), nullable=True),
        sa.Column("token_usage_id", sa.String(length=36), sa.ForeignKey("token_usage.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_retrieval_traces_task_id", "retrieval_traces", ["task_id"])
    op.create_index("ix_retrieval_traces_user_id", "retrieval_traces", ["user_id"])
    op.create_index("ix_retrieval_traces_api_token_id", "retrieval_traces", ["api_token_id"])
    op.create_index("ix_retrieval_traces_mcp_token_id", "retrieval_traces", ["mcp_token_id"])
    op.create_index("ix_retrieval_traces_query", "retrieval_traces", ["query"])
    op.create_index("ix_retrieval_traces_normalized_query", "retrieval_traces", ["normalized_query"])
    op.create_index("ix_retrieval_traces_mode", "retrieval_traces", ["mode"])
    op.create_index("ix_retrieval_traces_insufficient_evidence", "retrieval_traces", ["insufficient_evidence"])
    op.create_index("ix_retrieval_traces_model_supplement_used", "retrieval_traces", ["model_supplement_used"])
    op.create_index("ix_retrieval_traces_assembly_mode", "retrieval_traces", ["assembly_mode"])
    op.create_index("ix_retrieval_traces_token_usage_id", "retrieval_traces", ["token_usage_id"])
    op.create_index("ix_retrieval_traces_created_at", "retrieval_traces", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_retrieval_traces_created_at", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_token_usage_id", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_assembly_mode", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_model_supplement_used", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_insufficient_evidence", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_mode", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_normalized_query", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_query", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_mcp_token_id", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_api_token_id", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_user_id", table_name="retrieval_traces")
    op.drop_index("ix_retrieval_traces_task_id", table_name="retrieval_traces")
    op.drop_table("retrieval_traces")
