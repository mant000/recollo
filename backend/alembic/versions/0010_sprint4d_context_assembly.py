"""Sprint 4D Context Assembly

Revision ID: 0010_sprint4d_context
Revises: 0009_sprint4c_ft_idx
Create Date: 2026-07-09

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010_sprint4d_context"
down_revision: Union[str, None] = "0009_sprint4c_ft_idx"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "context_assemblies",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "retrieval_trace_id",
            sa.String(length=36),
            sa.ForeignKey("retrieval_traces.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("attention_hints", sa.JSON(), nullable=True),
        sa.Column("included_folders", sa.JSON(), nullable=True),
        sa.Column("included_documents", sa.JSON(), nullable=True),
        sa.Column("evidence_annotations", sa.JSON(), nullable=True),
        sa.Column("sources", sa.JSON(), nullable=True),
        sa.Column("source_markers", sa.JSON(), nullable=True),
        sa.Column("token_budget", sa.JSON(), nullable=True),
        sa.Column("token_estimate", sa.JSON(), nullable=True),
        sa.Column("included_content_ref", sa.Text(), nullable=True),
        sa.Column("filtered_content", sa.JSON(), nullable=True),
        sa.Column("filter_reasons", sa.JSON(), nullable=True),
        sa.Column("conflicting_sources", sa.JSON(), nullable=True),
        sa.Column("insufficient_evidence", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("allow_model_supplement", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("model_supplement_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("assembly_mode", sa.String(length=30), nullable=False, server_default="global_reasoning"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_context_assemblies_task_id", "context_assemblies", ["task_id"])
    op.create_index("ix_context_assemblies_retrieval_trace_id", "context_assemblies", ["retrieval_trace_id"])
    op.create_index("ix_context_assemblies_user_id", "context_assemblies", ["user_id"])
    op.create_index("ix_context_assemblies_query", "context_assemblies", ["query"])
    op.create_index("ix_context_assemblies_insufficient_evidence", "context_assemblies", ["insufficient_evidence"])
    op.create_index("ix_context_assemblies_model_supplement_used", "context_assemblies", ["model_supplement_used"])
    op.create_index("ix_context_assemblies_assembly_mode", "context_assemblies", ["assembly_mode"])
    op.create_index("ix_context_assemblies_created_at", "context_assemblies", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_context_assemblies_created_at", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_assembly_mode", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_model_supplement_used", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_insufficient_evidence", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_query", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_user_id", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_retrieval_trace_id", table_name="context_assemblies")
    op.drop_index("ix_context_assemblies_task_id", table_name="context_assemblies")
    op.drop_table("context_assemblies")

