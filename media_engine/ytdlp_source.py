import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Optional, List

import yt_dlp

from .models import MediaJob, ProbeResult, FormatInfo
from .progress import ProgressHook
from .cookie_manager import CookieManager


logger = logging.getLogger("yt-dlp-source")
DEFAULT_MEDIA_FORMAT = "bestvideo*+bestaudio/best"

# Check if aria2c is available for multi-connection downloads.
ARIA2C_AVAILABLE = shutil.which("aria2c") is not None

if ARIA2C_AVAILABLE:
    logger.info(
        "aria2c found — will use as external downloader "
        "for faster downloads"
    )


class DownloadCancelled(Exception):
    pass


class YtDlpSource:
    """Wraps yt-dlp for an individual media or playlist download.

    Authentication cookies are optional and isolated per operation.
    """

    def __init__(
        self,
        job_id: str,
        url: str,
        format_id: Optional[str],
        save_dir: Path,
        embed_subs: bool,
        cookie_path: Optional[Path] = None,
        is_playlist: bool = False
    ):
        self.job_id = job_id
        self.url = url
        self.format_id = (
            (format_id or "").strip()
            or DEFAULT_MEDIA_FORMAT
        )
        self.save_dir = save_dir
        self.embed_subs = embed_subs
        self.cookie_path = cookie_path
        self.is_playlist = is_playlist

        self.progress_hook = ProgressHook()
        self._cancel_flag = False
        self._added_time = time.time()
        self._metadata = None
        self._completed_files = []
        self._error = None


    @staticmethod
    def _friendly_error(error: Exception) -> str:

        message = str(error).lower()

        if (
            "sign in to confirm" in message
            or "not a bot" in message
        ):
            return (
                "YouTube requires authentication for this "
                "request. Anonymous downloading is unavailable."
            )

        if "private video" in message:
            return "This video is private."

        if "video unavailable" in message:
            return "This video is unavailable."

        if "requested format is not available" in message:
            return "The requested video quality is unavailable."

        if "http error 429" in message:
            return "Too many requests. Please try again later."

        if "http error 403" in message:
            return "The media provider denied access."

        if "unsupported url" in message:
            return "This media URL is unsupported."

        if "no space left on device" in message:
            return "Insufficient server storage."

        if "timed out" in message:
            return "The media provider connection timed out."

        return "Media download failed. Please check the URL."

    @staticmethod
    def _base_opts() -> dict:
        """Common options for media extraction and downloading."""

        return {
            'quiet': True,
            'no_warnings': False,

            # Filename handling will be improved separately.
            'restrictfilenames': True,

            # Download reliability.
            'concurrent_fragment_downloads': 16,
            'retries': 10,
            'fragment_retries': 10,

            # Use the installed JavaScript runtime.
            'js_runtimes': {
                'deno': {}
            },
        }

    @staticmethod
    def probe(
        url: str,
        cookie_path: Optional[Path] = None
    ) -> ProbeResult:

        ydl_opts = YtDlpSource._base_opts()

        ydl_opts.update({
            'skip_download': True,
            'extract_flat': 'in_playlist',
        })

        # Each probe receives an isolated temporary cookie file
        # when authentication is explicitly configured.
        with CookieManager.apply_cookie_options(
            ydl_opts, cookie_path
        ), yt_dlp.YoutubeDL(ydl_opts) as ydl:

            info = ydl.extract_info(url, download=False)

            is_playlist = 'entries' in info

            playlist_count = (
                len(info.get('entries', []))
                if is_playlist
                else 0
            )

            # Return playlist information.
            if is_playlist:
                return ProbeResult(
                    title=info.get('title', 'Playlist'),
                    duration=None,
                    thumbnail=None,
                    uploader=info.get('uploader', 'Unknown'),
                    formats=[],
                    subtitles=[],
                    url=url,
                    extractor=info.get('extractor', 'unknown'),
                    is_playlist=True,
                    playlist_count=playlist_count
                )

            formats = []

            for f in info.get('formats', []):

                # Filter out formats containing neither
                # video nor audio.
                if (
                    f.get('vcodec') == 'none'
                    and f.get('acodec') == 'none'
                ):
                    continue

                formats.append(
                    FormatInfo(
                        format_id=f.get('format_id', ''),
                        ext=f.get('ext', ''),
                        resolution=(
                            f.get('format_note')
                            or f.get('resolution')
                            or (
                                'audio only'
                                if f.get('vcodec') == 'none'
                                else 'unknown'
                            )
                        ),
                        fps=f.get('fps'),
                        vcodec=f.get('vcodec', 'none'),
                        acodec=f.get('acodec', 'none'),
                        filesize=(
                            f.get('filesize')
                            or f.get('filesize_approx')
                        ),
                        tbr=f.get('tbr'),
                        format_note=f.get('format_note', '')
                    )
                )

            # Keep the existing format-selection behavior.
            if formats:
                formats[-1].is_default = True

            subs = list(
                info.get('subtitles', {}).keys()
            )

            return ProbeResult(
                title=info.get('title', 'Unknown Title'),
                duration=info.get('duration'),
                thumbnail=info.get('thumbnail'),
                uploader=info.get('uploader', 'Unknown'),
                formats=formats,
                subtitles=subs,
                url=url,
                extractor=info.get('extractor', 'unknown'),
                is_playlist=False,
                playlist_count=0
            )

    def _progress_callback(self, d):

        if self._cancel_flag:
            raise DownloadCancelled(
                "Job was cancelled by user."
            )

        self.progress_hook.hook(d)

    async def start(self) -> None:
        """Begin download in a background thread."""

        self.save_dir.mkdir(
            parents=True,
            exist_ok=True
        )

        ydl_opts = YtDlpSource._base_opts()

        ydl_opts.update({
            'outtmpl': str(
                self.save_dir / '%(title)s.%(ext)s'
            ),
            'progress_hooks': [
                self._progress_callback
            ],
            'quiet': False,
        })

        # Preserve the existing aria2c configuration.
        if ARIA2C_AVAILABLE:
            ydl_opts['external_downloader'] = 'aria2c'

            ydl_opts['external_downloader_args'] = {
                'aria2c': [
                    '--min-split-size=1M',
                    '--max-connection-per-server=16',
                    '--split=16',
                    '--max-concurrent-downloads=4',
                ]
            }

        # Automatically select the best available quality.
        ydl_opts['format'] = self.format_id

        # Preserve the existing playlist limit.
        if self.is_playlist:
            ydl_opts['playlistend'] = 50

        # Subtitle configuration.
        if self.embed_subs:
            ydl_opts['writesubtitles'] = True
            ydl_opts['subtitleslangs'] = ['en']

        # Configure post-processors.
        postprocessors = []

        if self.embed_subs:
            postprocessors.append({
                'key': 'FFmpegEmbedSubtitle',
            })

        # Preserve existing merging configuration.
        ydl_opts['merge_output_format'] = 'mp4'

        if postprocessors:
            ydl_opts['postprocessors'] = postprocessors

        def _run():

            try:

                # Each download uses a separate temporary
                # cookie file when configured.
                with CookieManager.apply_cookie_options(
                    ydl_opts, self.cookie_path
                ), yt_dlp.YoutubeDL(ydl_opts) as ydl:

                    self._metadata = ydl.extract_info(
                        self.url,
                        download=True
                    )

                    self.progress_hook.status = "completed"

            except DownloadCancelled:

                self.progress_hook.status = "cancelled"

            except Exception as e:

                friendly_error = self._friendly_error(e)

                logger.error(
                    "Media download failed [%s]: %s",
                    self.job_id,
                    friendly_error
                )

                self.progress_hook.status = "error"
                self.progress_hook.error = friendly_error
                self._error = friendly_error

        # Run in a separate thread to avoid blocking asyncio.
        await asyncio.to_thread(_run)

        # Populate completed files after downloading.
        if self.progress_hook.status == "completed":
            self._scan_files()

    def _scan_files(self):

        self._completed_files = []

        idx = 0

        for p in self.save_dir.rglob('*'):

            if p.is_file():

                ext = p.suffix.lower()

                if ext in (
                    '.mp4',
                    '.mkv',
                    '.avi',
                    '.webm',
                    '.mov'
                ):
                    media_type = 'video'

                elif ext in (
                    '.mp3',
                    '.flac',
                    '.wav',
                    '.m4a',
                    '.ogg'
                ):
                    media_type = 'audio'

                elif ext in (
                    '.srt',
                    '.vtt',
                    '.ass'
                ):
                    media_type = 'subtitle'

                else:
                    media_type = None

                self._completed_files.append({
                    "index": idx,
                    "relative_path": p.name,
                    "absolute_path": str(p.absolute()),
                    "size": p.stat().st_size,
                    "media_type": media_type
                })

                idx += 1

    def cancel(self) -> None:
        self._cancel_flag = True

    def get_progress(self) -> MediaJob:

        snap = self.progress_hook.get_snapshot()

        # Calculate overall progress.
        prog_percent = 0.0

        if snap['total'] > 0:

            prog_percent = (
                snap['downloaded'] / snap['total']
            ) * 100.0

        elif snap['status'] == 'completed':

            prog_percent = 100.0

        name = self.url

        if self._metadata:
            name = self._metadata.get(
                'title',
                self.url
            )

        return MediaJob(
            id=self.job_id,
            name=name,
            state=snap['status'],
            progress=prog_percent,
            download_rate=snap['speed'],
            total_size=snap['total'],
            downloaded=snap['downloaded'],
            eta=snap['eta'],
            save_path=str(self.save_dir),
            added_time=self._added_time,
            error_message=snap['error'] or "",
            is_playlist=self.is_playlist
        )

    def get_media_files(self) -> List[dict]:
        return self._completed_files