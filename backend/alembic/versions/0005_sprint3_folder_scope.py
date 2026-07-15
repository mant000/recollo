"""Sprint 3 folder scope

Revision ID: 0005_sprint3_folder_scope
Revises: 0004_sprint3_parsing_tasks
Create Date: 2026-07-07

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005_sprint3_folder_scope"
down_revision: Union[str, None] = "0004_sprint3_parsing_tasks"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "folder_nodes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("data_source_id", sa.String(length=36), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_id", sa.String(length=36), sa.ForeignKey("folder_nodes.id", ondelete="CASCADE"), nullable=True),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("display_path", sa.Text(), nullable=False),
        sa.Column("name", sa.String(length=500), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("file_count", sa.Integer(), nullable=False),
        sa.Column("descendant_file_count", sa.Integer(), nullable=False),
        sa.Column("total_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("latest_modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parse_status_summary", sa.JSON(), nullable=True),
        sa.Column("index_status_summary", sa.JSON(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_folder_nodes_data_source_id", "folder_nodes", ["data_source_id"])
    op.create_index("ix_folder_nodes_parent_id", "folder_nodes", ["parent_id"])
    op.create_index("ix_folder_nodes_data_source_parent", "folder_nodes", ["data_source_id", "parent_id"])
    op.create_index("ix_folder_nodes_data_source_path", "folder_nodes", ["data_source_id", "path"], unique=True)
    op.create_index("ix_folder_nodes_path", "folder_nodes", ["path"])
    op.create_index("ix_folder_nodes_name", "folder_nodes", ["name"])
    op.create_index("ix_folder_nodes_depth", "folder_nodes", ["depth"])
    op.create_index("ix_folder_nodes_latest_modified_at", "folder_nodes", ["latest_modified_at"])
    op.create_index("ix_folder_nodes_created_at", "folder_nodes", ["created_at"])

    op.create_table(
        "folder_scope_blocks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("folder_node_id", sa.String(length=36), sa.ForeignKey("folder_nodes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("data_source_id", sa.String(length=36), sa.ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope_path", sa.Text(), nullable=False),
        sa.Column("scope_name", sa.String(length=500), nullable=False),
        sa.Column("direct_file_ids", sa.JSON(), nullable=True),
        sa.Column("child_folder_ids", sa.JSON(), nullable=True),
        sa.Column("file_type_summary", sa.JSON(), nullable=True),
        sa.Column("timeline_summary", sa.JSON(), nullable=True),
        sa.Column("latest_modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("authority_summary", sa.JSON(), nullable=True),
        sa.Column("parse_index_summary", sa.JSON(), nullable=True),
        sa.Column("scope_text", sa.Text(), nullable=False),
        sa.Column("source_anchor", sa.JSON(), nullable=True),
        sa.Column("token_count_estimate", sa.Integer(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_folder_scope_blocks_folder_node_id", "folder_scope_blocks", ["folder_node_id"], unique=True)
    op.create_index("ix_folder_scope_blocks_data_source_id", "folder_scope_blocks", ["data_source_id"])
    op.create_index(
        "ix_folder_scope_blocks_data_source_scope_path",
        "folder_scope_blocks",
        ["data_source_id", "scope_path"],
    )
    op.create_index("ix_folder_scope_blocks_scope_path", "folder_scope_blocks", ["scope_path"])
    op.create_index("ix_folder_scope_blocks_scope_name", "folder_scope_blocks", ["scope_name"])
    op.create_index("ix_folder_scope_blocks_latest_modified_at", "folder_scope_blocks", ["latest_modified_at"])
    op.create_index("ix_folder_scope_blocks_token_count_estimate", "folder_scope_blocks", ["token_count_estimate"])
    op.create_index("ix_folder_scope_blocks_created_at", "folder_scope_blocks", ["created_at"])

    op.add_column("files", sa.Column("folder_node_id", sa.String(length=36), nullable=True))
    op.add_column("files", sa.Column("ui_anchor", sa.JSON(), nullable=True))
    op.create_index("ix_files_folder_node_id", "files", ["folder_node_id"])
    op.create_foreign_key(
        "fk_files_folder_node_id_folder_nodes",
        "files",
        "folder_nodes",
        ["folder_node_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("chunks", sa.Column("ui_anchor", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("chunks", "ui_anchor")

    op.drop_constraint("fk_files_folder_node_id_folder_nodes", "files", type_="foreignkey")
    op.drop_index("ix_files_folder_node_id", table_name="files")
    op.drop_column("files", "ui_anchor")
    op.drop_column("files", "folder_node_id")

    op.drop_index("ix_folder_scope_blocks_created_at", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_token_count_estimate", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_latest_modified_at", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_scope_name", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_scope_path", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_data_source_scope_path", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_data_source_id", table_name="folder_scope_blocks")
    op.drop_index("ix_folder_scope_blocks_folder_node_id", table_name="folder_scope_blocks")
    op.drop_table("folder_scope_blocks")

    op.drop_index("ix_folder_nodes_created_at", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_latest_modified_at", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_depth", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_name", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_path", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_data_source_path", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_data_source_parent", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_parent_id", table_name="folder_nodes")
    op.drop_index("ix_folder_nodes_data_source_id", table_name="folder_nodes")
    op.drop_table("folder_nodes")
