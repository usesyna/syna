"""The search index of the memory: chunks with their text vector and embedding.

Nothing here copies who may read an item: project, level, audience, trash and
review status are read from ``memory_items`` at query time, so a change to any
of them applies to the next query. The rows below only say what the text of an
item looked like when it was indexed, and which model embedded it.
"""

import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    cast,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.dialects.postgresql.base import ischema_names
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import UserDefinedType

from syna.db import Base, UpdatedAtMixin, string_enum

# Dimensions of the vectors the approximate nearest neighbour index covers: the
# default of SYNA_EMBEDDING_DIMENSIONS. Other dimensions are searched exactly.
INDEXED_DIMENSIONS = 1536


class Vector(UserDefinedType):
    """A pgvector ``vector``, without dimensions unless given. Values are lists of floats."""

    cache_ok = True

    def __init__(self, dimensions: int | None = None) -> None:
        self.dimensions = dimensions

    def get_col_spec(self, **kw: object) -> str:
        return f"VECTOR({self.dimensions})" if self.dimensions else "VECTOR"

    def bind_processor(self, dialect: object):
        def process(value: list[float] | None) -> str | None:
            if value is None:
                return None
            return "[" + ",".join(repr(float(number)) for number in value) + "]"

        return process

    def result_processor(self, dialect: object, coltype: object):
        def process(value: str | None) -> list[float] | None:
            if value is None:
                return None
            inner = value.strip("[]")
            return [float(number) for number in inner.split(",")] if inner else []

        return process


# Reflection (Alembic comparisons) recognises the column type.
ischema_names["vector"] = Vector


class EmbeddingState(enum.StrEnum):
    # Waiting for the worker.
    PENDING = "pending"
    # Every chunk has a vector of the model that was current when it ran.
    EMBEDDED = "embedded"
    # The workspace has no embedding model: found by full text only.
    NOT_CONFIGURED = "not_configured"
    # Above the workspace's external processing ceiling: never sent, full text only.
    ABOVE_CEILING = "above_ceiling"
    # The provider refused in a way retrying will not fix (a key, a model name).
    FAILED = "failed"


class IndexedItem(UpdatedAtMixin, Base):
    """The state of one memory item in the index."""

    __tablename__ = "search_indexed_items"
    __table_args__ = (
        Index(
            "ix_search_indexed_items_embedding_backlog",
            "embedding_state",
            "embedding_requested_at",
            postgresql_where=text("embedding_state IN ('pending', 'failed')"),
        ),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memory_items.id", ondelete="CASCADE"), unique=True
    )
    # The item's content hash its chunks were built from.
    content_hash: Mapped[str] = mapped_column(String(64))
    # Version of the chunking and text analysis; older entries are rebuilt.
    index_version: Mapped[int] = mapped_column(Integer)
    embedding_state: Mapped[EmbeddingState] = mapped_column(
        string_enum(EmbeddingState, "embedding_state")
    )
    # When it last became pending or failed: what the sweeper compares.
    embedding_requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    embedding_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Last provider error, in words fit for an administrator; never content.
    embedding_error: Mapped[str | None] = mapped_column(Text)


class MemoryChunk(Base):
    """A piece of the text of an item; the item's title is part of every chunk."""

    __tablename__ = "memory_chunks"
    __table_args__ = (
        Index(None, "item_id"),
        Index("ix_memory_chunks_search_vector", "search_vector", postgresql_using="gin"),
    )

    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("memory_items.id", ondelete="CASCADE"))
    ordinal: Mapped[int] = mapped_column(Integer)
    # The chunk without the title; snippets come from here.
    body: Mapped[str] = mapped_column(Text)
    # SHA-256 of title and body: a chunk that did not change keeps its row and vector.
    content_hash: Mapped[str] = mapped_column(String(64))
    search_vector: Mapped[str] = mapped_column(TSVECTOR)
    embedding: Mapped[list[float] | None] = mapped_column(Vector())
    embedding_model: Mapped[str | None] = mapped_column(String(128))
    embedding_dimensions: Mapped[int | None] = mapped_column(Integer)


# Approximate nearest neighbours for the default dimensions only: the cast lets
# one untyped column hold vectors of any size while this index covers 1536.
Index(
    "ix_memory_chunks_embedding_hnsw",
    cast(MemoryChunk.embedding, Vector(INDEXED_DIMENSIONS)).label("embedding_indexed"),
    postgresql_using="hnsw",
    postgresql_ops={"embedding_indexed": "vector_cosine_ops"},
    postgresql_where=text(f"embedding_dimensions = {INDEXED_DIMENSIONS}"),
)
