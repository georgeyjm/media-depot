import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from app.handlers import BaseHandler
from app.db import Session
from app.models import Post, PostMedia
from app.models.enums import PostType, MediaType, UserAgent
from app.schemas import PostInfo, MediaAssetCreate
from app.utils.db import get_or_create_media_asset, link_post_media_asset, to_absolute_media_path
from app.utils.download import download_yt_dlp
from app.utils.helpers import remove_query_params, unescape_unicode


class BilibiliHandler(BaseHandler):
    '''Handler for Bilibili posts.'''
    
    PLATFORM_NAME = 'bilibili'
    PLATFORM_DISPLAY_NAME = 'BiliBili'
    FULL_URL_PATTERNS = (
        r'https?://(?:www\.)?bilibili\.com/video/(BV[a-zA-Z0-9]+)/?',
        # Videos that are part of an event redirect here
        r'https?://(?:www\.)?bilibili\.com/festival/[a-zA-Z0-9_-]+/?\?(?:[^#\s]*&)?bvid=(BV[a-zA-Z0-9]+)',
    )
    SHORT_URL_PATTERNS = ( # Share URL
        r'https?://(?:www\.)?b23\.tv/[a-zA-Z0-9]+',
        r'https?://(?:www\.)?bili2233\.cn/[a-zA-Z0-9]+',
    )
    JOB_TIMEOUT = 6 * 60 * 60  # A video can have hundreds of parts
    CREATOR_URL_PATTERN = r'(?:https?:)?//space\.bilibili\.com/(\d+)'

    def __init__(self):
        super().__init__()
        self.client.headers['User-Agent'] = UserAgent.MAC_EDGE

    def load(self, url: str) -> str:
        # Festival pages are removed some time after the event, but the videos stay available.
        # If the festival page still exists, the video page redirects to it.
        if match := re.match(self.FULL_URL_PATTERNS[1], url):
            url = f'https://www.bilibili.com/video/{match.group(1)}/'
        return super().load(url)

    def extract_media_urls(self) -> list[str]:
        raise NotImplementedError
    
    def get_post_type(self) -> PostType:
        # TODO: BiliBili posts are not supported yet
        return PostType.video
    
    def extract_info(self) -> PostInfo | None:
        '''Extract post metadata and information.'''
        assert self._resolved_url is not None and self._html is not None, 'Page is not loaded yet'
        if not self._soup:
            self._soup = BeautifulSoup(self._html, 'html.parser')
        
        # Check if post is non-existent
        if self._soup.select_one('.error-panel > .error-msg'):
            return None
        
        if festival_match := re.match(self.FULL_URL_PATTERNS[1], self._resolved_url):
            return self._extract_festival_info(festival_match.group(1))

        # Extract video-related info
        url = remove_query_params(self._resolved_url)
        post_type = self.get_post_type()
        url_match = re.match(self.FULL_URL_PATTERNS[0], self._resolved_url)
        if not url_match:
            if self._resolved_url == self._current_url:
                return None  # Video is deleted, so no redirect is performed
            else:
                raise ValueError(f'Cannot process Bilibili URL: {self._resolved_url}')
        platform_post_id = url_match.group(1)
        share_url = self._current_url
        title = None
        if el := self._soup.select_one('#viewbox_report > .video-info-title h1'):
            title = el.get('title') or el.get('data-title') or el.text
        caption_text = None
        if el := self._soup.select_one('#v_desc > .basic-desc-info > span'):
            caption_text = el.text
        platform_created_at = None
        if el := self._soup.select_one('#viewbox_report > .video-info-meta .pubdate-ip-text'):
            try:
                platform_created_at = datetime.strptime(el.text, '%Y-%m-%d %H:%M:%S')
                # Bilibili datetimes are in China Standard Time (UTC+8)
                platform_created_at = platform_created_at.replace(tzinfo=ZoneInfo('Asia/Shanghai'))
            except ValueError:
                pass
        
        # Extract creator-related info
        if creator_el := self._soup.select_one('#mirror-vdcon .up-panel-container > .up-info-container'):
            # Post with single creator
            creator_name_el = creator_el.select_one('.up-detail a.up-name')
            if creator_name_el is None:
                raise ValueError('Cannot locate creator name.')
            creator_name = creator_name_el.text.strip()
            creator_url = remove_query_params(creator_name_el.get('href'))
            url_match = re.search(self.CREATOR_URL_PATTERN, creator_url)
            if not url_match:
                raise ValueError(f'Cannot process Bilibili creator URL: {creator_url}')
            creator_platform_id = url_match.group(1)
            # profile_pic_url = creator_el.select_one('.up-avatar > .bili-avatar > img.bili-avatar-img').get('src').split('@')[0]
        else:
            # Post with multiple creators, only take the first one
            creator_el = self._soup.select_one('#mirror-vdcon .up-panel-container > .members-info-container .membersinfo-upcard')
            if creator_el is None:
                raise ValueError('Cannot find creator information.')
            creator_info_el = creator_el.select_one('.staff-info > a')
            if creator_info_el is None:
                raise ValueError('Cannot find creator information.')
            creator_name = creator_info_el.text.strip()
            creator_url_el = creator_el.select_one('.staff-info > a')
            assert creator_url_el is not None, 'Cannot find creator URL.'
            creator_url = creator_url_el.get('href', '')
            creator_url_match = re.match(self.CREATOR_URL_PATTERN, creator_url)
            if not creator_url_match:
                raise ValueError(f'Cannot process Bilibili creator URL: {creator_url}')
            creator_platform_id = creator_url_match.group(1)
            # profile_pic_url = creator_el.select_one('.avatar-img > img').get('src').split('@')[0]
        profile_pic_url = re.search(r'"upData":\s*{[^}]+?"face":\s*"(.+?)"', self._html)
        if profile_pic_url is not None:
            # Convert unicode literals to actual characters
            profile_pic_url = unescape_unicode(profile_pic_url.group(1))
        thumbnail_url = re.search(r'<meta[^>]+itemprop="thumbnailUrl"[^>]+content="(.+?)"[^>]*>', self._html) or \
            re.search(r'"thumbnailUrl":\s*\[\s*"([^"]+)".*?\],', self._html)
        if thumbnail_url is not None:
            thumbnail_url = thumbnail_url.group(1)
            if thumbnail_url.startswith('//'):
                thumbnail_url = 'https:' + thumbnail_url
            if '@' in thumbnail_url:
                thumbnail_url = thumbnail_url.split('@')[0]

        return PostInfo(
            platform_post_id=platform_post_id,
            post_type=post_type,
            url=url,
            share_url=share_url,
            title=title,
            caption_text=caption_text,
            platform_created_at=platform_created_at,
            platform_account_id=creator_platform_id,
            username=creator_name,
            display_name=creator_name,
            profile_pic_url=profile_pic_url,
            thumbnail_url=thumbnail_url,
        )
    
    def _extract_festival_info(self, bvid: str) -> PostInfo | None:
        '''Extract post metadata from a festival page, which has a different layout and data than a video page.'''
        initial_state = self._extract_initial_state()
        video_info = initial_state.get('videoInfo')
        if not video_info:
            raise ValueError(f'Video data not found in festival page: {self._resolved_url}')
        if video_info['bvid'] != bvid:
            return None  # For unknown videos, the page shows another video of the festival instead

        # The cover and profile picture are only in the list of all videos of the festival
        episode = next((e for e in initial_state.get('sectionEpisodes') or [] if e.get('bvid') == bvid), {})
        thumbnail_url = episode.get('cover')
        if thumbnail_url:
            thumbnail_url = re.sub(r'^(?:http:)?//', 'https://', thumbnail_url)

        return PostInfo(
            platform_post_id=bvid,
            post_type=self.get_post_type(),
            url=f'https://www.bilibili.com/video/{bvid}/',
            share_url=self._current_url,
            title=video_info['title'],
            caption_text=video_info.get('desc') or None,
            platform_created_at=datetime.fromtimestamp(video_info['pubdate'], tz=ZoneInfo('Asia/Shanghai')),
            platform_account_id=str(video_info['upMid']),
            username=video_info['upName'],
            display_name=video_info['upName'],
            profile_pic_url=(episode.get('author') or {}).get('face'),
            thumbnail_url=thumbnail_url,
        )

    # TODO: This can actually be a class method, or store post so it becomes an instance method
    def download(self, db: Session, post: Post) -> list[PostMedia]:
        '''Download all media from the post.
        
        Returns:
            List of PostMedia objects.
        '''
        if post.post_type != PostType.video:
            raise NotImplementedError('Post is not a video.')

        # Check if post already has media downloaded
        # Fast path: if there's a completed job AND all files exist, skip download
        # TODO: What if job record was deleted, or media downloaded without a job?
        if post.has_completed_job() and post.all_media_exists():
            return post.media_items
        
        assert self.DOWNLOAD_DIR is not None, 'Download directory is not set'
        part_titles = self._extract_part_titles()
        if len(part_titles) <= 1:
            file_paths = download_yt_dlp(url=post.url, download_dir=self.DOWNLOAD_DIR)
            return [self._link_video(db, post, file_path, post.url, i) for i, file_path in enumerate(file_paths)]

        # Stored here rather than in extract_info, so that posts which already exist get it too
        post.metadata_ = {**(post.metadata_ or {}), 'part_titles': part_titles}
        db.commit()

        # One part at a time, so that a retry continues where the last attempt stopped
        downloaded = {
            post_media.position: post_media for post_media in post.media_items
            if to_absolute_media_path(post_media.file_path).exists()
        }
        post_medias = []
        for i in range(len(part_titles)):
            if i in downloaded:
                post_medias.append(downloaded[i])
                continue
            url = f'{post.url}?p={i + 1}'
            for file_path in download_yt_dlp(url=url, download_dir=self.DOWNLOAD_DIR):
                post_medias.append(self._link_video(db, post, file_path, url, i))
        return post_medias

    def _extract_initial_state(self) -> dict[str, Any]:
        '''Data embedded in the page as JavaScript. Empty if the page does not contain it.'''
        assert self._html is not None, 'Page is not loaded yet'
        match = re.search(r'window\.__INITIAL_STATE__\s*=\s*', self._html)
        if not match:
            return {}
        initial_state, _ = json.JSONDecoder().raw_decode(self._html, match.end())
        return initial_state

    def _extract_part_titles(self) -> list[str]:
        '''
        Titles of the parts (分P) of the video, in order. A regular video has one part.
        Empty if the page does not contain the list.
        '''
        initial_state = self._extract_initial_state()
        video_data = initial_state.get('videoData') or initial_state.get('videoInfo') or {}  # Latter on festival pages
        return [page['part'] for page in video_data.get('pages') or []]

    def _link_video(self, db: Session, post: Post, file_path: Path, url: str, position: int) -> PostMedia:
        media_asset = get_or_create_media_asset(db=db, media_asset_info=MediaAssetCreate(
            media_type=MediaType.video,
            url=url,
            file_path=str(file_path),
        ))
        return link_post_media_asset(db=db, post=post, media_asset=media_asset, position=position)
