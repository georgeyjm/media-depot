from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import AppSetting
from app.schemas.user_settings import UserSettings


def get_user_settings(db: Session) -> UserSettings:
    '''Read from the database every time, so the api and the workers see a change immediately.'''
    return UserSettings(**{row.key: row.value for row in db.query(AppSetting).all()})


def save_user_settings(db: Session, changes: dict[str, Any]) -> None:
    '''Does not commit.'''
    for key, value in changes.items():
        db.execute(insert(AppSetting).values(key=key, value=value).on_conflict_do_update(
            index_elements=['key'], set_={'value': value},
        ))
    db.expire_all()
