"""Sprint 3 parsing tasks

Revision ID: 0004_sprint3_parsing_tasks
Revises: 0003_sprint2_files
Create Date: 2026-07-07

"""
from typing import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_sprint3_parsing_tasks"
down_revision: Union[str, None] = "0003_sprint2_files"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "file_documents",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("file_id", sa.String(length=36), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("parser_name", sa.String(length=100), nullable=False),
        sa.Column("parser_version", sa.String(length=50), nullable=False),
        sa.Column("parse_status", sa.String(length=30), nullable=False),
        sa.Column("language", sa.String(length=30), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("outline", sa.JSON(), nullable=True),
        sa.Column("extracted_text_path", sa.Text(), nullable=True),
        sa.Column("extracted_text_preview", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("sheet_count", sa.Integer(), nullable=True),
        sa.Column("slide_count", sa.Integer(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("column_count", sa.Integer(), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=False),
        sa.Column("token_count_estimate", sa.Integer(), nullable=False),
        sa.Column("parse_warnings", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_file_documents_file_id", "file_documents", ["file_id"], unique=True)
    op.create_index("ix_file_documents_parser_name", "file_documents", ["parser_name"])
    op.create_index("ix_file_documents_parse_status", "file_documents", ["parse_status"])
    op.create_index("ix_file_documents_language", "file_documents", ["language"])
    op.create_index("ix_file_documents_title", "file_documents", ["title"])
    op.create_index("ix_file_documents_page_count", "file_documents", ["page_count"])
    op.create_index("ix_file_documents_created_at", "file_documents", ["created_at"])

    op.create_table(
        "chunks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("file_id", sa.String(length=36), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("file_document_id", sa.String(length=36), sa.ForeignKey("file_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("chunk_type", sa.String(length=30), nullable=False),
        sa.Column("title_path", sa.Text(), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("normalized_content", sa.Text(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("line_start", sa.Integer(), nullable=True),
        sa.Column("line_end", sa.Integer(), nullable=True),
        sa.Column("sheet_name", sa.String(length=200), nullable=True),
        sa.Column("row_start", sa.Integer(), nullable=True),
        sa.Column("row_end", sa.Integer(), nullable=True),
        sa.Column("column_start", sa.Integer(), nullable=True),
        sa.Column("column_end", sa.Integer(), nullable=True),
        sa.Column("slide_no", sa.Integer(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("token_count_estimate", sa.Integer(), nullable=False),
        sa.Column("quality", sa.String(length=30), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("file_document_id", "chunk_index", name="uq_chunks_document_index"),
    )
    op.create_index("ix_chunks_file_id", "chunks", ["file_id"])
    op.create_index("ix_chunks_file_document_id", "chunks", ["file_document_id"])
    op.create_index("ix_chunks_chunk_type", "chunks", ["chunk_type"])
    op.create_index("ix_chunks_title_path", "chunks", ["title_path"])
    op.create_index("ix_chunks_content", "chunks", ["content"])
    op.create_index("ix_chunks_normalized_content", "chunks", ["normalized_content"])
    op.create_index("ix_chunks_search_text", "chunks", ["search_text"])
    op.create_index("ix_chunks_page_start", "chunks", ["page_start"])
    op.create_index("ix_chunks_line_start", "chunks", ["line_start"])
    op.create_index("ix_chunks_sheet_name", "chunks", ["sheet_name"])
    op.create_index("ix_chunks_row_start", "chunks", ["row_start"])
    op.create_index("ix_chunks_slide_no", "chunks", ["slide_no"])
    op.create_index("ix_chunks_token_count_estimate", "chunks", ["token_count_estimate"])
    op.create_index("ix_chunks_quality", "chunks", ["quality"])
    op.create_index("ix_chunks_created_at", "chunks", ["created_at"])

    op.create_table(
        "tasks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("task_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.String(length=36), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=True),
        sa.Column("user_id", sa.String(length=36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("error_code", sa.String(length=100), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("retry_count", sa.Integer(), nullable=False),
        sa.Column("max_retries", sa.Integer(), nullable=False),
        sa.Column("locked_by", sa.String(length=100), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_tasks_task_type", "tasks", ["task_type"])
    op.create_index("ix_tasks_status", "tasks", ["status"])
    op.create_index("ix_tasks_priority", "tasks", ["priority"])
    op.create_index("ix_tasks_file_id", "tasks", ["file_id"])
    op.create_index("ix_tasks_user_id", "tasks", ["user_id"])
    op.create_index("ix_tasks_error_code", "tasks", ["error_code"])
    op.create_index("ix_tasks_locked_by", "tasks", ["locked_by"])
    op.create_index("ix_tasks_locked_at", "tasks", ["locked_at"])
    op.create_index("ix_tasks_created_at", "tasks", ["created_at"])
    op.create_index("ix_tasks_updated_at", "tasks", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_tasks_updated_at", table_name="tasks")
    op.drop_index("ix_tasks_created_at", table_name="tasks")
    op.drop_index("ix_tasks_locked_at", table_name="tasks")
    op.drop_index("ix_tasks_locked_by", table_name="tasks")
    op.drop_index("ix_tasks_error_code", table_name="tasks")
    op.drop_index("ix_tasks_user_id", table_name="tasks")
    op.drop_index("ix_tasks_file_id", table_name="tasks")
    op.drop_index("ix_tasks_priority", table_name="tasks")
    op.drop_index("ix_tasks_status", table_name="tasks")
    op.drop_index("ix_tasks_task_type", table_name="tasks")
    op.drop_table("tasks")

    op.drop_index("ix_chunks_created_at", table_name="chunks")
    op.drop_index("ix_chunks_quality", table_name="chunks")
    op.drop_index("ix_chunks_token_count_estimate", table_name="chunks")
    op.drop_index("ix_chunks_slide_no", table_name="chunks")
    op.drop_index("ix_chunks_row_start", table_name="chunks")
    op.drop_index("ix_chunks_sheet_name", table_name="chunks")
    op.drop_index("ix_chunks_line_start", table_name="chunks")
    op.drop_index("ix_chunks_page_start", table_name="chunks")
    op.drop_index("ix_chunks_search_text", table_name="chunks")
    op.drop_index("ix_chunks_normalized_content", table_name="chunks")
    op.drop_index("ix_chunks_content", table_name="chunks")
    op.drop_index("ix_chunks_title_path", table_name="chunks")
    op.drop_index("ix_chunks_chunk_type", table_name="chunks")
    op.drop_index("ix_chunks_file_document_id", table_name="chunks")
    op.drop_index("ix_chunks_file_id", table_name="chunks")
    op.drop_table("chunks")

    op.drop_index("ix_file_documents_created_at", table_name="file_documents")
    op.drop_index("ix_file_documents_page_count", table_name="file_documents")
    op.drop_index("ix_file_documents_title", table_name="file_documents")
    op.drop_index("ix_file_documents_language", table_name="file_documents")
    op.drop_index("ix_file_documents_parse_status", table_name="file_documents")
    op.drop_index("ix_file_documents_parser_name", table_name="file_documents")
    op.drop_index("ix_file_documents_file_id", table_name="file_documents")
    op.drop_table("file_documents")
