"""Sprint 2 files and hosted storage

Revision ID: 0003_sprint2_files
Revises: 0002_sprint1_users
Create Date: 2026-07-07

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_sprint2_files"
down_revision: Union[str, None] = "0002_sprint1_users"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_sources",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=True),
        sa.Column("display_path", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("allowed_extensions", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_data_sources_name", "data_sources", ["name"])
    op.create_index("ix_data_sources_source_type", "data_sources", ["source_type"])
    op.create_index("ix_data_sources_status", "data_sources", ["status"])
    op.create_index("ix_data_sources_created_by", "data_sources", ["created_by"])
    op.create_index("ix_data_sources_created_at", "data_sources", ["created_at"])

    op.create_table(
        "files",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("logical_file_id", sa.String(length=36), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("previous_file_id", sa.String(length=36), sa.ForeignKey("files.id", ondelete="SET NULL"), nullable=True),
        sa.Column("data_source_id", sa.String(length=36), sa.ForeignKey("data_sources.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("source_type", sa.String(length=30), nullable=False),
        sa.Column("original_name", sa.String(length=500), nullable=False),
        sa.Column("source_path", sa.Text(), nullable=False),
        sa.Column("display_path", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("mime_type", sa.String(length=200), nullable=True),
        sa.Column("extension", sa.String(length=30), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("modified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("uploaded_by", sa.String(length=36), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column("is_authoritative", sa.Boolean(), nullable=False),
        sa.Column("text_extractable", sa.Boolean(), nullable=False),
        sa.Column("file_status", sa.String(length=30), nullable=False),
        sa.Column("convert_status", sa.String(length=30), nullable=False),
        sa.Column("index_status", sa.String(length=30), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_files_logical_file_id", "files", ["logical_file_id"])
    op.create_index("ix_files_previous_file_id", "files", ["previous_file_id"])
    op.create_index("ix_files_data_source_id", "files", ["data_source_id"])
    op.create_index("ix_files_source_type", "files", ["source_type"])
    op.create_index("ix_files_original_name", "files", ["original_name"])
    op.create_index("ix_files_storage_key", "files", ["storage_key"], unique=True)
    op.create_index("ix_files_extension", "files", ["extension"])
    op.create_index("ix_files_size_bytes", "files", ["size_bytes"])
    op.create_index("ix_files_content_hash", "files", ["content_hash"])
    op.create_index("ix_files_uploaded_at", "files", ["uploaded_at"])
    op.create_index("ix_files_uploaded_by", "files", ["uploaded_by"])
    op.create_index("ix_files_is_current", "files", ["is_current"])
    op.create_index("ix_files_is_authoritative", "files", ["is_authoritative"])
    op.create_index("ix_files_file_status", "files", ["file_status"])
    op.create_index("ix_files_convert_status", "files", ["convert_status"])
    op.create_index("ix_files_index_status", "files", ["index_status"])
    op.create_index("ix_files_deleted_at", "files", ["deleted_at"])

    op.create_table(
        "system_settings",
        sa.Column("key", sa.String(length=100), primary_key=True),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("updated_by", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("system_settings")

    op.drop_index("ix_files_deleted_at", table_name="files")
    op.drop_index("ix_files_index_status", table_name="files")
    op.drop_index("ix_files_convert_status", table_name="files")
    op.drop_index("ix_files_file_status", table_name="files")
    op.drop_index("ix_files_is_authoritative", table_name="files")
    op.drop_index("ix_files_is_current", table_name="files")
    op.drop_index("ix_files_uploaded_by", table_name="files")
    op.drop_index("ix_files_uploaded_at", table_name="files")
    op.drop_index("ix_files_content_hash", table_name="files")
    op.drop_index("ix_files_size_bytes", table_name="files")
    op.drop_index("ix_files_extension", table_name="files")
    op.drop_index("ix_files_storage_key", table_name="files")
    op.drop_index("ix_files_original_name", table_name="files")
    op.drop_index("ix_files_source_type", table_name="files")
    op.drop_index("ix_files_data_source_id", table_name="files")
    op.drop_index("ix_files_previous_file_id", table_name="files")
    op.drop_index("ix_files_logical_file_id", table_name="files")
    op.drop_table("files")

    op.drop_index("ix_data_sources_created_at", table_name="data_sources")
    op.drop_index("ix_data_sources_created_by", table_name="data_sources")
    op.drop_index("ix_data_sources_status", table_name="data_sources")
    op.drop_index("ix_data_sources_source_type", table_name="data_sources")
    op.drop_index("ix_data_sources_name", table_name="data_sources")
    op.drop_table("data_sources")
