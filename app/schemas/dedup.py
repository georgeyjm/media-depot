from typing import Literal, Optional

from pydantic import BaseModel

from app.models.enums import MediaType


class DedupPostRef(BaseModel):
    '''A post that uses a media asset, as an item or as its thumbnail.'''
    post_id: int
    title: Optional[str]  # Falls back to the caption, like in the library
    platform: str
    position: Optional[int]  # None when the asset is only the post's thumbnail
    is_thumbnail: bool


class DedupAsset(BaseModel):
    id: int
    file_path: str
    media_type: MediaType
    file_format: Optional[str]
    file_size: Optional[int]
    width: Optional[int]
    height: Optional[int]
    posts: list[DedupPostRef]


class DedupCandidateResponse(BaseModel):
    id: int
    distance: int
    suggested_keep_id: int
    asset_a: DedupAsset
    asset_b: DedupAsset


class DedupLastDecisionResponse(BaseModel):
    '''The decision that can currently be undone.'''
    candidate_id: int
    action: Literal['merge', 'distinct']
    kept_width: Optional[int] = None
    kept_height: Optional[int] = None


class DedupStatsResponse(BaseModel):
    pending: int
    last_decision: Optional[DedupLastDecisionResponse]


class DedupUndoRequest(BaseModel):
    candidate_id: int


class DedupUndoResponse(DedupStatsResponse):
    reopened_id: Optional[int]
    missing: int  # References not restored because their post was deleted


class DedupResolveRequest(BaseModel):
    action: Literal['merge', 'distinct']
    keep_asset_id: Optional[int] = None
