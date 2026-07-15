from datetime import datetime
from uuid import uuid4

from sqlalchemy import BigInteger
from sqlalchemy import DateTime
from sqlalchemy import ForeignKey
from sqlalchemy import Index
from sqlalchemy import Integer
from sqlalchemy import JSON
from sqlalchemy import String
from sqlalchemy import Text
from sqlalchemy import func
from sqlalchemy.orm import Mapped
from sqlalchemy.orm import mapped_column
from sqlalchemy.orm import relationship

from app.db.base import Base


class FolderNode(Base):
    __tablename__ = "folder_nodes"
    __table_args__ = (
        Index("ix_folder_nodes_data_source_id", "data_source_id"),
        Index("ix_folder_nodes_parent_id", "parent_id"),
        Index("ix_folder_nodes_data_source_parent", "data_source_id", "parent_id"),
        Index("ix_folder_nodes_data_source_path", "data_source_id", "path", unique=True),
        Index("ix_folder_nodes_path", "path"),
        Index("ix_folder_nodes_name", "name"),
        Index("ix_folder_nodes_depth", "depth"),
        Index("ix_folder_nodes_latest_modified_at", "latest_modified_at"),
        Index("ix_folder_nodes_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    data_source_id: Mapped[str] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("folder_nodes.id", ondelete="CASCADE"))
    path: Mapped[str] = mapped_column(Text, nullable=False)
    display_path: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(String(500), nullable=False)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    descendant_file_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    latest_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parse_status_summary: Mapped[dict | None] = mapped_column(JSON)
    index_status_summary: Mapped[dict | None] = mapped_column(JSON)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    data_source: Mapped["DataSource"] = relationship(back_populates="folder_nodes")
    parent: Mapped["FolderNode | None"] = relationship(remote_side=[id], back_populates="children")
    children: Mapped[list["FolderNode"]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
        single_parent=True,
    )
    files: Mapped[list["File"]] = relationship(back_populates="folder_node")
    scope_block: Mapped["FolderScopeBlock | None"] = relationship(
        back_populates="folder_node",
        cascade="all, delete-orphan",
    )


class FolderScopeBlock(Base):
    __tablename__ = "folder_scope_blocks"
    __table_args__ = (
        Index("ix_folder_scope_blocks_folder_node_id", "folder_node_id", unique=True),
        Index("ix_folder_scope_blocks_data_source_id", "data_source_id"),
        Index("ix_folder_scope_blocks_data_source_scope_path", "data_source_id", "scope_path"),
        Index("ix_folder_scope_blocks_scope_path", "scope_path"),
        Index("ix_folder_scope_blocks_scope_name", "scope_name"),
        Index("ix_folder_scope_blocks_latest_modified_at", "latest_modified_at"),
        Index("ix_folder_scope_blocks_token_count_estimate", "token_count_estimate"),
        Index("ix_folder_scope_blocks_created_at", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    folder_node_id: Mapped[str] = mapped_column(ForeignKey("folder_nodes.id", ondelete="CASCADE"), nullable=False)
    data_source_id: Mapped[str] = mapped_column(ForeignKey("data_sources.id", ondelete="CASCADE"), nullable=False)
    scope_path: Mapped[str] = mapped_column(Text, nullable=False)
    scope_name: Mapped[str] = mapped_column(String(500), nullable=False)
    direct_file_ids: Mapped[list[str] | None] = mapped_column(JSON)
    child_folder_ids: Mapped[list[str] | None] = mapped_column(JSON)
    file_type_summary: Mapped[dict | None] = mapped_column(JSON)
    timeline_summary: Mapped[dict | None] = mapped_column(JSON)
    latest_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    authority_summary: Mapped[dict | None] = mapped_column(JSON)
    parse_index_summary: Mapped[dict | None] = mapped_column(JSON)
    scope_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_anchor: Mapped[dict | None] = mapped_column(JSON)
    token_count_estimate: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    metadata_: Mapped[dict | None] = mapped_column("metadata", JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    folder_node: Mapped[FolderNode] = relationship(back_populates="scope_block")
