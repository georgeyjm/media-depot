from typing import Optional

from pydantic import BaseModel, Field

from app.config import settings


class UserSettings(BaseModel):
    '''Settings editable in the UI, with the defaults used until they are changed there.'''
    dedup_threshold: int = Field(default_factory=lambda: settings.DEDUP_PHASH_THRESHOLD)


class UserSettingsUpdate(BaseModel):
    dedup_threshold: Optional[int] = Field(default=None, ge=0, le=64)
