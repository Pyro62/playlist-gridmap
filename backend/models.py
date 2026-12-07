import enum
from datetime import datetime

import numpy as np
from database import Base
from sqlalchemy import DateTime, Enum, Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column
from pgvector.sqlalchemy import Vector
from sqlalchemy.sql import func


class EmbedStatus(str, enum.Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class Track(Base):
    __tablename__ = "tracks"

    id: Mapped[int] = mapped_column(primary_key=True)
    isrc: Mapped[str] = mapped_column(String, unique=True)  # isrc code, unique for each track
    name: Mapped[str] = mapped_column(String)
    artist: Mapped[str] = mapped_column(String)
    album: Mapped[str | None] = mapped_column(String)
    duration_ms: Mapped[int | None]
    image_url: Mapped[str | None] = mapped_column(String)
    embed_status: Mapped[EmbedStatus] = mapped_column(
        Enum(
            EmbedStatus,
            name="embed_status",
            values_callable=lambda e: [m.value for m in e],  # store "pending", not "PENDING"
        ),
        default=EmbedStatus.PENDING,
        server_default=EmbedStatus.PENDING.value,
        index=True,
    )
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # when a worker set in_progress; for stale-claim reclaim
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")  # embed attempts so far; caps retries on poison tracks
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PreviewEmbedding(Base):
    __tablename__ = "previewembeddings"

    isrc: Mapped[str] = mapped_column(String, ForeignKey("tracks.isrc"), primary_key=True)
    embedding: Mapped[np.ndarray | None] = mapped_column(Vector(512))
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeadLetterPreview(Base):
    __tablename__ = "deadletterspreview"

    id: Mapped[int] = mapped_column(primary_key=True)
    isrc: Mapped[str | None] = mapped_column(String, ForeignKey("tracks.isrc"), unique=True)  # isrc code, unique for each track
    name: Mapped[str] = mapped_column(String)
    artist: Mapped[str] = mapped_column(String)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())

