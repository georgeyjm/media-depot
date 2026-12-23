import time
import hashlib
import re
import uuid
from pathlib import Path
from typing import Any, Optional, Literal
from urllib.parse import urlparse, unquote
from mimetypes import guess_extension

import httpx
import magic
from yt_dlp import YoutubeDL
from gallery_dl import config as gdl_config
from gallery_dl.job import DownloadJob

from app.config import settings
from app.models.enums import UserAgent
from app.utils.helpers import sanitize_filename


# Cookie handling lives in app.utils.cookies; re-exported here because handlers
# import these names from this module.
from app.utils.cookies import (  # noqa: F401
    _cookie_cache_info,
    _emitted_cookie_warnings,
    _extract_and_save_cookies,
    _get_cookie_file,
    _warn_cookies_once,
    get_all_cookies,
    refresh_cookies_from_browser,
)


def _get_valid_extensions(format: str) -> list[str]:
    '''
    Get valid extensions for a given format.
    '''
    return {
        'jpeg': ['.jpg', '.jpeg'],
        'png': ['.png'],
        'gif': ['.gif'],
        'webp': ['.webp'],
        'heif': ['.heic', '.heif'],
        'avif': ['.avif'],
        'bmp': ['.bmp'],
        'tiff': ['.tiff', '.tif'],
        'mp4': ['.mp4', '.m4v'],
        'quicktime': ['.mov', '.qt'],
        'webm': ['.webm'],
        'matroska': ['.mkv', '.webm'],
        'avi': ['.avi'],
    }.get(format, [])


def _detect_file_format(file_path: Path) -> str | None:
    '''Detect actual file format using libmagic.'''
    try:
        description = magic.from_file(str(file_path)).lower()
    except Exception:
        return None

    if 'jpeg' in description:
        return 'jpeg'
    elif 'png' in description:
        return 'png'
    elif 'gif' in description:
        return 'gif'
    elif 'webp' in description or 'web/p' in description:
        return 'webp'
    elif 'heif' in description or 'heic' in description:
        return 'heif'
    elif 'avif' in description:
        return 'avif'
    elif 'bmp' in description:
        return 'bmp'
    elif 'tiff' in description:
        return 'tiff'
    elif 'mp4' in description or 'iso media' in description:
        return 'mp4'
    elif 'quicktime' in description:
        return 'quicktime'
    elif 'webm' in description:
        return 'webm'
    elif 'matroska' in description:
        return 'matroska'
    elif 'avi' in description:
        return 'avi'
    return None


def _fix_file_extension(file_path: Path) -> Path:
    '''
    Check if file extension matches actual format and rename if needed.

    Returns the (possibly new) file path.
    '''
    detected_format = _detect_file_format(file_path)
    if not detected_format:
        return file_path
    valid_exts = _get_valid_extensions(detected_format)
    if not valid_exts:
        return file_path
    current_ext = file_path.suffix.lower()
    if current_ext in valid_exts:
        return file_path

    # Extension mismatch - rename to preferred extension (first in list)
    new_ext = valid_exts[0]
    new_path = file_path.with_suffix(new_ext)
    if new_path.exists():
        # Handle conflicts
        unique_id = uuid.uuid4().hex[:8]
        new_path = file_path.parent / f'{file_path.stem}_{unique_id}{new_ext}'

    file_path.rename(new_path)
    return new_path


def _yt_dlp_file_paths(info: dict[str, Any]) -> list[Path]:
    '''Final paths of all files behind a yt-dlp result, in playlist order.'''
    if 'entries' in info:
        return [path for entry in info['entries'] for path in _yt_dlp_file_paths(entry)]
    # Set by yt-dlp after merging and post-processing, also when the file had already been downloaded
    return [Path(download['filepath']) for download in info['requested_downloads']]


def download_yt_dlp(
    url: str,
    download_dir: Path = settings.MEDIA_ROOT_DIR,
    extra_options: Optional[dict[str, Any]] = None,
) -> list[Path]:
    '''
    Download a video, or every video of a playlist, using yt-dlp.

    Args:
        url: The URL of the video or playlist to download.
        download_dir: The directory to download to.
        extra_options: Extra options to pass to yt-dlp.

    Returns:
        list[Path]: Paths to the downloaded videos, in playlist order.
    '''
    cookie_file = _get_cookie_file()
    ydl_options = {
        'paths': {'home': str(download_dir)},  # Note yt_dlp will create the download_dir directory if it doesn't exist
        # Filenames are limited to 255 bytes, and a Chinese character takes 3
        'outtmpl': '[%(id)s] %(title).200B.%(ext)s',
        'format': 'bestvideo+bestaudio/best',
        'cookiefile': str(cookie_file) if cookie_file else None,
        **(extra_options or {}),
    }

    with YoutubeDL(ydl_options) as ydl:
        info = ydl.extract_info(url, download=True)
    return _yt_dlp_file_paths(info)


class _GalleryDlPathCollector:
    '''
    gallery-dl does not return downloaded file paths
    So we use duck-typing to replace job.out with this custom Collector
    '''
    def __init__(self):
        self.paths: list[Path] = []

    def success(self, path):
        self.paths.append(Path(path))

    def skip(self, path):
        pass

    def start(self, path):
        pass


def download_gallery_dl(
    url: str,
    download_dir: Path = settings.MEDIA_ROOT_DIR,
    filename: Optional[str] = None,
    extractor: Optional[str] = None,
    extra_options: Optional[dict[str, Any]] = None,
) -> list[Path]:
    '''
    Download media using gallery-dl.

    Args:
        url: The URL to download from.
        download_dir: The directory to download files to.
        filename: Optional filename template (gallery-dl format, e.g., '{post_shortcode}_{num}.{extension}').
        extractor: Optional extractor name (e.g., 'instagram', 'twitter') for extractor-specific config.
        extra_options: Extra options to pass to gallery-dl config.

    Returns:
        list[Path]: List of paths to downloaded files.
    '''
    gdl_config.load()

    cookie_file = _get_cookie_file()
    if cookie_file:
        gdl_config.set(('extractor',), 'cookies', str(cookie_file))
        if extractor:
            gdl_config.set(('extractor', extractor), 'cookies', str(cookie_file))

    # Configure base download directory
    gdl_config.set(('extractor',), 'base-directory', str(download_dir))
    # Disable subdirectory creation
    gdl_config.set(('extractor',), 'directory', [])

    # Set filename template if provided
    if filename:
        if extractor:
            gdl_config.set(('extractor', extractor), 'filename', filename)
        else:
            gdl_config.set(('extractor',), 'filename', filename)

    # Apply extra options
    if extra_options:
        for key, value in extra_options.items():
            if isinstance(key, tuple):
                gdl_config.set(key[:-1], key[-1], value)
            else:
                # Assume it's an extractor-level option
                if extractor:
                    gdl_config.set(('extractor', extractor), key, value)
                else:
                    gdl_config.set(('extractor',), key, value)

    # Run download with custom output handler
    job = DownloadJob(url)
    job.out = _GalleryDlPathCollector()
    job.run()

    return job.out.paths


def _determine_file_extension(response: httpx.Response, fallback: Optional[str] = None) -> str:
    '''
    Determine the file extension from the an HTTP response.
    
    Args:
        response: The HTTP response.
        fallback: The fallback extension to use if the extension cannot be determined otherwise.

    Returns:
        The file extension.
    '''
    # Try to infer from Content-Type header
    content_type = response.headers.get('Content-Type', '')
    extension = {
        'image/jpeg': '.jpg',
        'image/jpg': '.jpg',
        'image/png': '.png',
        'image/heic': '.heic',
        'image/heif': '.heif',
        'image/heic-sequence': '.heic',
        'image/heif-sequence': '.heif',
        'image/gif': '.gif',
        'image/webp': '.webp',
        'video/mp4': '.mp4',
        'video/webm': '.webm',
        'video/hevc': '.hevc',
        'video/quicktime': '.mov',
        'video/x-msvideo': '.avi',
        'video/x-matroska': '.mkv',
        'video/x-m4v': '.m4v',
        'video/3gpp': '.3gp',
        'video/x-flv': '.flv',
        'video/x-ms-wmv': '.wmv',
    }.get(content_type, guess_extension(content_type))
    if extension:
        return extension
    
    # Try to extract from URL
    path_ext = Path(urlparse(str(response.url)).path).suffix
    if path_ext:
        extension = path_ext
    elif fallback:
        if fallback.startswith('.'):
            extension = fallback
        else:
            extension = '.' + fallback
    else:
        # This shouldn't happen
        print(f'Could not determine file extension for URL: {response.url}')
        print(f'Content-Type: {content_type}')
        print(f'Headers: {response.headers}')
        extension = ''
    
    # Fix unwanted extensions
    extension = extension.replace('.jpeg', '.jpg')
    
    return extension


def _determine_filename(response: httpx.Response) -> str:
    '''
    Determine the filename from an HTTP response.
    
    Args:
        response: The HTTP response.
    '''
    # Try to extract filename from Content-Disposition header
    content_disposition = response.headers.get('Content-Disposition', '')
    filename = None
    if content_disposition:
        # Format: attachment; filename="file.jpg" or attachment; filename*=UTF-8''file.jpg
        filename_match = re.search(
            r'filename[*]?=(?:UTF-8\'\')?["\']?([^"\';]+)["\']?',
            content_disposition,
            re.IGNORECASE
        )
        if filename_match:
            filename = unquote(filename_match.group(1))
    
    # Extract filename from URL
    if not filename:
        parsed_url = urlparse(str(response.url))
        filename = Path(unquote(parsed_url.path)).name
    
    # If still no filename, generate one from hashing the URL
    if not filename or filename == '/':
        filename = hashlib.md5(str(response.url).encode()).hexdigest()[:8]
    
    return filename


def download_file(
    url: str,
    download_dir: Path = settings.MEDIA_ROOT_DIR,
    filename: Optional[str] = None,
    extension_fallback: Optional[str] = None,
    use_cookies: bool = False,
    chunk_size: int = 1024 * 1024,
    timeout: float = 60.0,
    headers: Optional[dict[str, str]] = None,
    overwrite: bool = False,
    retries: int = 8,
) -> Path:
    '''
    Download a file from an arbitrary URL with resume support.
    
    Args:
        url: The URL of the file to download.
        download_dir: The directory to download the file to. Defaults to MEDIA_ROOT_DIR.
        filename: Optional filename for the downloaded file (without extension). If not provided, will be
                  extracted from URL or Content-Disposition header.
        extension_fallback: Optional extension to use if the extension cannot be determined from the Content-Type header.
        use_cookies: Whether to use cookies from the cookie file. Defaults to False.
        chunk_size: Size of chunks to read in bytes. Defaults to 1MB.
        timeout: Request timeout in seconds. Defaults to 60.0. For large files, consider using a larger value (e.g., 600.0).
        headers: Optional custom headers to include in the request.
        overwrite: Whether to overwrite existing files. Defaults to False.
        retries: Number of retry attempts if resume is supported. Defaults to 8. If resume is not supported, only one attempt is made.
    
    Returns:
        Path: The path to the downloaded file.
    
    Raises:
        httpx.HTTPError: If the HTTP request fails.
        httpx.TimeoutException: If the request times out.
        ValueError: If filename cannot be determined.
    '''
    # The per-media-type subdirectories (media/thumbnail, media/profile_pic, ...)
    # are derived from the media type at call time, so nothing else creates them.
    download_dir.mkdir(parents=True, exist_ok=True)

    # Prepare request headers and cookies
    request_headers = {
        'User-Agent': UserAgent.MAC_EDGE,
        'Accept': '*/*',
        'Accept-Encoding': 'gzip, deflate',  # Universal support; XHS CDN rejects identity/br/zstd
        'Connection': 'keep-alive',
    }
    if headers:
        request_headers.update(headers)
    cookies = None
    if use_cookies:
        cookies = get_all_cookies()
    
    # Default timeout is 60s, but for large files we should use at least 600s (10 minutes)
    httpx_timeout = httpx.Timeout(
        connect=10.0,
        read=timeout,
        write=15.0,
        pool=10.0,
    )
    # Set limits for download stability
    limits = httpx.Limits(
        max_connections=10,
        max_keepalive_connections=5,
        keepalive_expiry=45.0,
    )
    
    extension = None
    file_path = None
    file_exists = False
    resume_supported = False
    expected_size = None
    
    with httpx.Client(cookies=cookies, timeout=httpx_timeout, limits=limits, follow_redirects=True) as client:
        try:
            # Make a HEAD request to check for resume support
            test_response = client.head(url, headers=request_headers, follow_redirects=True)
            test_response.raise_for_status()
            if test_response.headers.get('Accept-Ranges') == 'bytes':
                # Server supports Range requests
                resume_supported = True
                if not filename:
                    filename = _determine_filename(test_response)
                extension = _determine_file_extension(test_response, extension_fallback)
                expected_size = test_response.headers.get('Content-Length')  # TODO: Check this when download is finished
        except (httpx.HTTPStatusError, httpx.RequestError) as e:
            # HEAD not supported or failed, we'll determine from GET response with Range header
            try:
                test_response = client.get(url, headers={'Range': 'bytes=0-0', **request_headers}, follow_redirects=True)
                if test_response.status_code == 206:  # Partial Content
                    resume_supported = True
                    if not filename and test_response.headers.get('Content-Disposition'):
                        filename = _determine_filename(test_response)
                    if test_response.headers.get('Content-Type'):
                        extension = _determine_file_extension(test_response, extension_fallback)
                    if content_range := test_response.headers.get('Content-Range'):
                        expected_size = int(content_range.split('/')[-1])
            except Exception as e:
                pass
        
        # Determine filename and extension by making a GET request
        if not filename or not extension or not expected_size:
            try:
                with client.stream('GET', url, headers=request_headers) as response:
                    response.raise_for_status()
                    if filename is None:
                        filename = _determine_filename(response)
                    if extension is None:
                        extension = _determine_file_extension(response, extension_fallback)
                    if expected_size is None:
                        expected_size = response.headers.get('Content-Length')
            except Exception as e:
                print(f'Failed to GET url: {url}: {e}')
                print(f'Current info: {filename}, {extension}, {expected_size}')
                raise
        
        # Determine final file name and path
        final_filename = sanitize_filename(filename + extension)
        if not final_filename:
            raise ValueError(f'Could not determine filename for URL: {url}')
        file_path = download_dir / final_filename
        file_exists = file_path.exists()
        
        # Handle existing files
        if file_exists:
            # Note this could be from a previous worker attempt to download the same file
            # Do we want to delete it?
            if overwrite:
                # Overwrite mode: delete existing file
                file_path.unlink()
                file_exists = False
            else:
                # Find a unique filename by appending a short UUID
                stem = file_path.stem
                suffix = file_path.suffix
                while file_path.exists():
                    unique_id = uuid.uuid4().hex[:8]
                    file_path = download_dir / f'{stem}_{unique_id}{suffix}'
                file_exists = False
        
        max_attempts = retries if resume_supported else 1
        
        last_exception = None
        for attempt in range(max_attempts):
            try:
                # Check if we should resume
                resume_from = 0
                if resume_supported and file_path.exists() and not overwrite:
                    file_size = file_path.stat().st_size
                    if file_size > 0:
                        resume_from = file_size
                        request_headers['Range'] = f'bytes={resume_from}-'
                
                with client.stream('GET', url, headers=request_headers) as response:
                    response.raise_for_status()
                    
                    file_mode = 'wb'  # Write mode
                    if resume_from > 0:
                        # Resuming from previous download
                        if response.status_code == 206:  # Partial Content
                            # Server supports range requests, resume successful
                            file_mode = 'ab'  # Append mode
                        elif response.status_code == 200:
                            # Server doesn't support range requests, restart download
                            file_mode = 'wb'  # Write mode
                            # Make a new request without the Range header
                            response.close()
                            request_headers.pop('Range', None)
                            with client.stream('GET', url, headers=request_headers) as response:
                                response.raise_for_status()
                                for chunk in response.iter_bytes(chunk_size=chunk_size):
                                    f.write(chunk)
                            file_path = _fix_file_extension(file_path)
                            return file_path
                        else:
                            response.raise_for_status()
                    
                    with file_path.open(file_mode) as f:
                        for chunk in response.iter_bytes(chunk_size=chunk_size):
                            f.write(chunk)

                    file_path = _fix_file_extension(file_path)
                    return file_path
            
            except (httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.ConnectTimeout, httpx.HTTPStatusError) as e:
                last_exception = e
                # # If this is the last attempt, delete the file and re-raise
                # if attempt == max_attempts - 1:
                #     if file_path.exists() and not file_exists:
                #         try:
                #             file_path.unlink()
                #         except Exception:
                #             # Ignore errors during cleanup
                #             pass
                #     raise
                # # Otherwise, continue to next attempt (only if resume is supported)
                # if not resume_supported:
                #     # If resume is not supported, we only try once, so re-raise
                #     if file_path.exists() and not file_exists:
                #         try:
                #             file_path.unlink()
                #         except Exception:
                #             pass
                #     raise

                # Remove Range header for next attempt (will be re-added if file still exists)
                request_headers.pop('Range', None)
                time.sleep(2 * 2 ** attempt)
                continue
            except Exception as e:
                last_exception = e
                request_headers.pop('Range', None)
                time.sleep(2 * 2 ** attempt)
                continue
        
        # If we get here, all retries failed
        if file_path and file_path.exists() and not file_exists:
            try:
                file_path.unlink()
            except Exception:
                pass
        if last_exception:
            raise last_exception
        raise httpx.HTTPError(f'Failed to download {url} after {max_attempts} attempts')


def hash_file(
    file_path: Path,
    hash_type: Literal['sha256', 'md5', 'sha1'] = 'sha256',
    buffer_size: Optional[int] = None,
) -> str:
    '''
    Hash a file using specified hash algorithm.
    Note that when dealing with relatively small files, no buffers are needed.
    
    Args:
        file_path: The path to the file to hash.
        hash_type: The hash algorithm to use. Defaults to SHA-256.
        buffer_size: The buffer size to use for reading the file. If None, the file will be read in one go.
    
    Returns:
        str: The SHA-256 hash of the file.
    '''
    with file_path.open('rb', buffering=0) as f:
        if buffer_size is None:
            hash_value = hashlib.file_digest(f, hash_type).hexdigest()
        else:
            hash_func = getattr(hashlib, hash_type)
            while True:
                data = f.read(buffer_size)
                if not data:
                    break
                hash_func.update(data)
            hash_value = hash_func.hexdigest()
    return hash_value
