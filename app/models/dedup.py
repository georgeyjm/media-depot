from datetime import datetime
from typing import Any, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base, TimestampMixin
from app.models.enums import DedupStatus


class MediaFingerprint(Base, TimestampMixin):
    '''
    Perceptual fingerprint of an image MediaAsset, used to find visually similar duplicates.
    Lives in its own table so media_assets never needs a hand-written ALTER.
    '''
    __tablename__ = 'media_fingerprints'

    media_asset_id: Mapped[int] = mapped_column(ForeignKey('media_assets.id', ondelete='CASCADE'), primary_key=True)
    algo: Mapped[str] = mapped_column(String(32), nullable=False)
    phash: Mapped[int] = mapped_column(BigInteger, nullable=False)  # 64-bit hash stored as signed
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    height: Mapped[int] = mapped_column(Integer, nullable=False)

    media_asset: Mapped['MediaAsset'] = relationship()

    def __repr__(self) -> str:
        return f'<MediaFingerprint {self.media_asset_id}:{self.phash & 0xFFFFFFFFFFFFFFFF:016x}>'


class DedupCandidate(Base, TimestampMixin):
    '''
    A pair of visually similar MediaAssets awaiting (or having received) a manual decision.
    Pairs are stored with asset_a_id < asset_b_id. Asset FKs are SET NULL so resolved rows
    survive as history after the losing asset is deleted.
    '''
    __tablename__ = 'dedup_candidates'

    id: Mapped[int] = mapped_column(primary_key=True)
    asset_a_id: Mapped[Optional[int]] = mapped_column(ForeignKey('media_assets.id', ondelete='SET NULL'), nullable=True)
    asset_b_id: Mapped[Optional[int]] = mapped_column(ForeignKey('media_assets.id', ondelete='SET NULL'), nullable=True)
    distance: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[DedupStatus] = mapped_column(nullable=False, default=DedupStatus.pending)
    kept_asset_id: Mapped[Optional[int]] = mapped_column(ForeignKey('media_assets.id', ondelete='SET NULL'), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    asset_a: Mapped[Optional['MediaAsset']] = relationship(foreign_keys=[asset_a_id])
    asset_b: Mapped[Optional['MediaAsset']] = relationship(foreign_keys=[asset_b_id])

    __table_args__ = (
        UniqueConstraint('asset_a_id', 'asset_b_id', name='uq_dedup_candidate_pair'),
        Index('ix_dedup_candidates_status_distance', 'status', 'distance'),
        Index('ix_dedup_candidates_asset_b', 'asset_b_id'),
    )

    def __repr__(self) -> str:
        return f'<DedupCandidate {self.asset_a_id}~{self.asset_b_id}:{self.status}>'


class DedupLastDecision(Base, TimestampMixin):
    '''
    The most recent manual dedup decision, so it can be undone. Holds at most one row (id 1):
    each new decision replaces it, and undoing removes it.
    '''
    __tablename__ = 'dedup_last_decision'

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False, default=1)
    candidate_id: Mapped[int] = mapped_column(ForeignKey('dedup_candidates.id', ondelete='CASCADE'), nullable=False)
    # Everything a merge changed (see merge_assets); None for a 'not duplicate' decision
    merge_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True), nullable=True)
