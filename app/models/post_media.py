from typing import Optional

from sqlalchemy import ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models import Base, TimestampMixin
from app.models.enums import MediaType


class PostMedia(Base, TimestampMixin):
    '''
    Association table between Post and MediaAsset.
    '''
    __tablename__ = 'post_media'

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey('posts.id', ondelete='CASCADE'), nullable=False, index=True)
    media_asset_id: Mapped[int] = mapped_column(ForeignKey('media_assets.id', ondelete='RESTRICT'), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    
    # Relationships
    post: Mapped['Post'] = relationship(back_populates='media_items')
    media_asset: Mapped['MediaAsset'] = relationship(back_populates='post_media_refs')

    # Constraints
    __table_args__ = (
        UniqueConstraint('post_id', 'media_asset_id', name='uq_post_media_asset'),
    )

    @property
    def media_type(self) -> MediaType:
        return self.media_asset.media_type

    @property
    def file_path(self) -> str:
        return self.media_asset.file_path

    @property
    def part_title(self) -> Optional[str]:
        '''Title of this item within the post, for videos with several parts (Bilibili).'''
        part_titles = (self.post.metadata_ or {}).get('part_titles', [])
        return part_titles[self.position] if self.position < len(part_titles) else None

    def __repr__(self) -> str:
        return f'<PostMedia {self.post_id} -> {self.media_asset_id}>'
