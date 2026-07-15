"""Sprint 4A LLM foundation

Revision ID: 0006_sprint4a_llm_foundation
Revises: 0005_sprint3_folder_scope
Create Date: 2026-07-08

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_sprint4a_llm_foundation"
down_revision: Union[str, None] = "0005_sprint3_folder_scope"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "model_configs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("api_key_encrypted", sa.Text(), nullable=True),
        sa.Column("model_name", sa.String(length=100), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("is_local", sa.Boolean(), nullable=False),
        sa.Column("price_config", sa.JSON(), nullable=True),
        sa.Column("last_test_status", sa.String(length=30), nullable=False),
        sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_model_configs_provider", "model_configs", ["provider"])
    op.create_index("ix_model_configs_name", "model_configs", ["name"])
    op.create_index("ix_model_configs_model_name", "model_configs", ["model_name"])
    op.create_index("ix_model_configs_is_active", "model_configs", ["is_active"])
    op.create_index("ix_model_configs_is_local", "model_configs", ["is_local"])
    op.create_index("ix_model_configs_last_test_status", "model_configs", ["last_test_status"])
    op.create_index("ix_model_configs_created_by", "model_configs", ["created_by"])
    op.create_index("ix_model_configs_created_at", "model_configs", ["created_at"])

    op.create_table(
        "prompt_configs",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("prompt_type", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("variables_schema", sa.JSON(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("prompt_type", "version", name="uq_prompt_configs_type_version"),
    )
    op.create_index("ix_prompt_configs_prompt_type", "prompt_configs", ["prompt_type"])
    op.create_index("ix_prompt_configs_name", "prompt_configs", ["name"])
    op.create_index("ix_prompt_configs_is_default", "prompt_configs", ["is_default"])
    op.create_index("ix_prompt_configs_is_active", "prompt_configs", ["is_active"])
    op.create_index("ix_prompt_configs_created_by", "prompt_configs", ["created_by"])
    op.create_index("ix_prompt_configs_created_at", "prompt_configs", ["created_at"])

    op.create_table(
        "token_usage",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_id", sa.String(length=36), sa.ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("api_token_id", sa.String(length=36), nullable=True),
        sa.Column("mcp_token_id", sa.String(length=36), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("mode", sa.String(length=30), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("context_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("token_is_estimated", sa.Boolean(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=False),
        sa.Column("estimated_cost", sa.Numeric(12, 6), nullable=True),
        sa.Column("included_folder_ids", sa.JSON(), nullable=True),
        sa.Column("included_file_ids", sa.JSON(), nullable=True),
        sa.Column("included_chunk_ids", sa.JSON(), nullable=True),
        sa.Column("filtered_files", sa.JSON(), nullable=True),
        sa.Column("filtered_chunks", sa.JSON(), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_token_usage_task_id", "token_usage", ["task_id"])
    op.create_index("ix_token_usage_user_id", "token_usage", ["user_id"])
    op.create_index("ix_token_usage_api_token_id", "token_usage", ["api_token_id"])
    op.create_index("ix_token_usage_mcp_token_id", "token_usage", ["mcp_token_id"])
    op.create_index("ix_token_usage_provider", "token_usage", ["provider"])
    op.create_index("ix_token_usage_model", "token_usage", ["model"])
    op.create_index("ix_token_usage_mode", "token_usage", ["mode"])
    op.create_index("ix_token_usage_total_tokens", "token_usage", ["total_tokens"])
    op.create_index("ix_token_usage_latency_ms", "token_usage", ["latency_ms"])
    op.create_index("ix_token_usage_success", "token_usage", ["success"])
    op.create_index("ix_token_usage_created_at", "token_usage", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_token_usage_created_at", table_name="token_usage")
    op.drop_index("ix_token_usage_success", table_name="token_usage")
    op.drop_index("ix_token_usage_latency_ms", table_name="token_usage")
    op.drop_index("ix_token_usage_total_tokens", table_name="token_usage")
    op.drop_index("ix_token_usage_mode", table_name="token_usage")
    op.drop_index("ix_token_usage_model", table_name="token_usage")
    op.drop_index("ix_token_usage_provider", table_name="token_usage")
    op.drop_index("ix_token_usage_mcp_token_id", table_name="token_usage")
    op.drop_index("ix_token_usage_api_token_id", table_name="token_usage")
    op.drop_index("ix_token_usage_user_id", table_name="token_usage")
    op.drop_index("ix_token_usage_task_id", table_name="token_usage")
    op.drop_table("token_usage")

    op.drop_index("ix_prompt_configs_created_at", table_name="prompt_configs")
    op.drop_index("ix_prompt_configs_created_by", table_name="prompt_configs")
    op.drop_index("ix_prompt_configs_is_active", table_name="prompt_configs")
    op.drop_index("ix_prompt_configs_is_default", table_name="prompt_configs")
    op.drop_index("ix_prompt_configs_name", table_name="prompt_configs")
    op.drop_index("ix_prompt_configs_prompt_type", table_name="prompt_configs")
    op.drop_table("prompt_configs")

    op.drop_index("ix_model_configs_created_at", table_name="model_configs")
    op.drop_index("ix_model_configs_created_by", table_name="model_configs")
    op.drop_index("ix_model_configs_last_test_status", table_name="model_configs")
    op.drop_index("ix_model_configs_is_local", table_name="model_configs")
    op.drop_index("ix_model_configs_is_active", table_name="model_configs")
    op.drop_index("ix_model_configs_model_name", table_name="model_configs")
    op.drop_index("ix_model_configs_name", table_name="model_configs")
    op.drop_index("ix_model_configs_provider", table_name="model_configs")
    op.drop_table("model_configs")
