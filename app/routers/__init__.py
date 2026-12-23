from app.routers.downloads import router as downloads_router
from app.routers.posts import router as posts_router
from app.routers.media import router as media_router
from app.routers.jobs import router as jobs_router
from app.routers.dedup import router as dedup_router
from app.routers.user_settings import router as user_settings_router

__all__ = ['downloads_router', 'posts_router', 'media_router', 'jobs_router', 'dedup_router', 'user_settings_router']
