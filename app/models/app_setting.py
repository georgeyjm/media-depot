from typing import Any

from sqlalchemy import String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, TimestampMixin


class AppSetting(Base, TimestampMixin):
    '''
    A setting changed in the settings modal. Key/value, so adding a setting needs no new column.
    Read through app.utils.user_settings, which supplies types and defaults.
    '''
    __tablename__ = 'app_settings'

    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
