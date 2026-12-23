import json
import re
from collections.abc import Iterator
from datetime import datetime, timezone
from typing import Any

from bs4 import BeautifulSoup

from app.handlers import BaseHandler
from app.db import Session
from app.models import Post, PostMedia
from app.models.enums import PostType, MediaType
from app.schemas import PostInfo
from app.utils.db import download_media_asset_from_url, link_post_media_asset
from app.utils.helpers import remove_query_params


def _iter_dicts(node: Any) -> Iterator[dict[str, Any]]:
    '''Yield every dict nested anywhere inside a decoded JSON value.'''
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_dicts(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_dicts(value)


class ThreadsHandler(BaseHandler):
    '''
    Handler for Threads posts.

    Neither yt-dlp nor gallery-dl supports Threads, so this reads the post JSON embedded in the
    public post page. No login is needed.
    '''

    PLATFORM_NAME = 'threads'
    PLATFORM_DISPLAY_NAME = 'Threads'
    FULL_URL_PATTERNS = (
        r'https?://(?:www\.)?threads\.(?:com|net)/@[a-zA-Z0-9._]+/post/([a-zA-Z0-9_-]+)/?',
    )
    SHORT_URL_PATTERNS = (
        r'https?://(?:www\.)?threads\.(?:com|net)/(?:share|t)/[a-zA-Z0-9_-]+/?',
    )

    # Values of "media_type" in the post JSON
    MEDIA_TYPE_IMAGE = 1
    MEDIA_TYPE_VIDEO = 2
    MEDIA_TYPE_CAROUSEL = 8
    MEDIA_TYPE_TEXT = 19

    # Enough to fill a 9:16 library card at 2x
    THUMBNAIL_MIN_SIZE = (450, 800)

    def __init__(self):
        super().__init__()
        # Without an HTML Accept header, Threads returns a page without the post data
        self.client.headers['Accept'] = 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
        self._media_items: list[dict[str, Any]] = []

    def get_post_type(self, media_type: int) -> PostType:
        return {
            self.MEDIA_TYPE_IMAGE: PostType.carousel,  # Single image is also treated as carousel
            self.MEDIA_TYPE_VIDEO: PostType.video,
            self.MEDIA_TYPE_CAROUSEL: PostType.carousel,
        }.get(media_type, PostType.unknown)

    def _find_post_data(self, shortcode: str) -> dict[str, Any]:
        '''
        Find the JSON object of the requested post in the page.
        The page also embeds unrelated recommended posts, so the shortcode must match.
        '''
        assert self._html is not None, 'Page is not loaded yet'
        soup = BeautifulSoup(self._html, 'html.parser')
        for script in soup.find_all('script', type='application/json'):
            if not script.string or shortcode not in script.string:
                continue
            for node in _iter_dicts(json.loads(script.string)):
                if node.get('code') == shortcode and 'media_type' in node and 'taken_at' in node:
                    return node
        raise ValueError(f'Post data for {shortcode} not found in page: {self._resolved_url}')

    @staticmethod
    def _get_largest_url(versions: list[dict[str, Any]] | None) -> str | None:
        if not versions:
            return None
        return max(versions, key=lambda v: (v.get('width') or 0) * (v.get('height') or 0))['url']

    def _get_image_url(self, media: dict[str, Any]) -> str | None:
        return self._get_largest_url((media.get('image_versions2') or {}).get('candidates'))

    def _get_thumbnail_url(self, media: dict[str, Any]) -> str | None:
        '''
        Get the smallest version of the image that still looks sharp in the library.
        Falls back to the largest version if all are smaller than that.
        '''
        candidates = (media.get('image_versions2') or {}).get('candidates')
        if not candidates:
            return None
        largest = max(candidates, key=lambda c: c['width'] * c['height'])
        aspect_ratio = largest['width'] / largest['height']
        min_width, min_height = self.THUMBNAIL_MIN_SIZE
        suitable = [
            c for c in candidates
            if c['width'] >= min_width and c['height'] >= min_height
            # Skip the square crops that are listed along with the resized versions
            and abs(c['width'] / c['height'] / aspect_ratio - 1) < 0.02
        ]
        return min(suitable, key=lambda c: c['width'] * c['height'], default=largest)['url']

    def extract_media_urls(self, post_data: dict[str, Any]) -> list[dict[str, Any]]:
        '''
        Extract the media of a post, in display order.

        Returns:
            List of dicts with 'media_type' and 'url'. Empty for text-only posts.
        '''
        if post_data['media_type'] == self.MEDIA_TYPE_TEXT:
            return []

        media_items = []
        for media in post_data.get('carousel_media') or [post_data]:
            if media['media_type'] == self.MEDIA_TYPE_VIDEO:
                media_type, url = MediaType.video, self._get_largest_url(media.get('video_versions'))
            elif media['media_type'] == self.MEDIA_TYPE_IMAGE:
                media_type, url = MediaType.image, self._get_image_url(media)
            else:
                raise NotImplementedError(f'Unsupported Threads media type: {media["media_type"]}')
            if not url:
                raise ValueError(f'No {media_type} URL found in Threads post {post_data["code"]}')
            media_items.append({'media_type': media_type, 'url': url})
        return media_items

    def extract_info(self) -> PostInfo | None:
        '''Extract post metadata from the JSON embedded in the post page.'''
        assert self._resolved_url is not None and self._html is not None, 'Page is not loaded yet'

        match = re.match(self.FULL_URL_PATTERNS[0], self._resolved_url)
        if not match:
            # Deleted posts redirect to the homepage, and invalid share links do not redirect at all
            if 'error=invalid_post' in self._resolved_url or re.match(self.SHORT_URL_PATTERNS[0], self._resolved_url):
                return None
            raise ValueError(f'Cannot process Threads URL: {self._resolved_url}')

        post_data = self._find_post_data(match.group(1))
        self._media_items = self.extract_media_urls(post_data)
        user_data = post_data['user']

        return PostInfo(
            platform_post_id=post_data['code'],
            post_type=self.get_post_type(post_data['media_type']),
            url=remove_query_params(self._resolved_url),
            share_url=self._current_url,
            title=None,  # Threads doesn't have titles
            caption_text=(post_data.get('caption') or {}).get('text'),
            platform_created_at=datetime.fromtimestamp(post_data['taken_at'], tz=timezone.utc),
            platform_account_id=user_data['pk'],
            username=user_data.get('username'),
            display_name=user_data.get('full_name'),
            profile_pic_url=user_data.get('profile_pic_url'),
            thumbnail_url=self._get_thumbnail_url(post_data),
        )

    def download(self, db: Session, post: Post) -> list[PostMedia]:
        '''Download all media from the post.

        Returns:
            List of PostMedia objects. Empty for text-only posts.
        '''
        # Check if post already has media downloaded
        if post.has_completed_job() and post.all_media_exists():
            return post.media_items

        max_caption_length = 25
        filename_prefix = f'[{post.platform_post_id}] {(post.caption_text or "")[:max_caption_length].strip()}'

        post_medias = []
        for i, media_item in enumerate(self._media_items):
            media_asset = download_media_asset_from_url(
                db=db,
                url=media_item['url'],
                media_type=media_item['media_type'],
                download_dir=self.DOWNLOAD_DIR,
                filename=f'{filename_prefix}_{i}' if len(self._media_items) > 1 else filename_prefix,
            )
            post_media = link_post_media_asset(db=db, post=post, media_asset=media_asset, position=i)
            post_medias.append(post_media)

        return post_medias
