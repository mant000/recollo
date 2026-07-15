"""Sprint 4C full-text search indexes

Revision ID: 0009_sprint4c_ft_idx
Revises: 0008_sprint4c_nav
Create Date: 2026-07-09

"""
from typing import Sequence
from typing import Union

from alembic import op

revision: str = "0009_sprint4c_ft_idx"
down_revision: Union[str, None] = "0008_sprint4c_nav"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE INDEX IF NOT EXISTS ix_files_original_name_trgm ON files USING gin (original_name gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_files_display_path_trgm ON files USING gin (display_path gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_files_source_path_trgm ON files USING gin (source_path gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_file_documents_title_trgm ON file_documents USING gin (title gin_trgm_ops)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_file_documents_preview_trgm "
        "ON file_documents USING gin (extracted_text_preview gin_trgm_ops)"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_chunks_search_text_trgm ON chunks USING gin (search_text gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chunks_content_trgm ON chunks USING gin (content gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_chunks_title_path_trgm ON chunks USING gin (title_path gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_folder_nodes_name_trgm ON folder_nodes USING gin (name gin_trgm_ops)")
    op.execute("CREATE INDEX IF NOT EXISTS ix_folder_nodes_display_path_trgm ON folder_nodes USING gin (display_path gin_trgm_ops)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_folder_scope_blocks_scope_text_trgm "
        "ON folder_scope_blocks USING gin (scope_text gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_folder_scope_blocks_scope_path_trgm "
        "ON folder_scope_blocks USING gin (scope_path gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_folder_scope_blocks_scope_name_trgm "
        "ON folder_scope_blocks USING gin (scope_name gin_trgm_ops)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_folder_scope_blocks_scope_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_folder_scope_blocks_scope_path_trgm")
    op.execute("DROP INDEX IF EXISTS ix_folder_scope_blocks_scope_text_trgm")
    op.execute("DROP INDEX IF EXISTS ix_folder_nodes_display_path_trgm")
    op.execute("DROP INDEX IF EXISTS ix_folder_nodes_name_trgm")
    op.execute("DROP INDEX IF EXISTS ix_chunks_title_path_trgm")
    op.execute("DROP INDEX IF EXISTS ix_chunks_content_trgm")
    op.execute("DROP INDEX IF EXISTS ix_chunks_search_text_trgm")
    op.execute("DROP INDEX IF EXISTS ix_file_documents_preview_trgm")
    op.execute("DROP INDEX IF EXISTS ix_file_documents_title_trgm")
    op.execute("DROP INDEX IF EXISTS ix_files_source_path_trgm")
    op.execute("DROP INDEX IF EXISTS ix_files_display_path_trgm")
    op.execute("DROP INDEX IF EXISTS ix_files_original_name_trgm")
