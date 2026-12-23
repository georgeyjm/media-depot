from fastapi import APIRouter

from app.db import SessionDep
from app.schemas.user_settings import UserSettings, UserSettingsUpdate
from app.utils.dedup import rescan_candidates
from app.utils.user_settings import get_user_settings, save_user_settings


router = APIRouter()


@router.get('/settings')
def read_settings(db: SessionDep) -> UserSettings:
    return get_user_settings(db)


@router.patch('/settings')
def update_settings(update: UserSettingsUpdate, db: SessionDep) -> UserSettings:
    '''Change the given settings. A higher dedup threshold also queues the existing pairs it now covers.'''
    old_threshold = get_user_settings(db).dedup_threshold
    save_user_settings(db, update.model_dump(exclude_none=True))
    updated = get_user_settings(db)
    if updated.dedup_threshold > old_threshold:
        rescan_candidates(db)
    db.commit()
    return updated
