import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Optional, List

import yt_dlp

from .models import MediaJob, ProbeResult, FormatInfo
from .progress import ProgressHook
from .final_media import FinalPaths, OutputError, inspect_file
from .cookie_manager import CookieManager


logger = logging.getLogger("yt-dlp-source")
DEFAULT_MEDIA_FORMAT = "bestvideo*+bestaudio/best"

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

        if "postprocess" in message or "unable to merge" in message:
            return "Media processing or merging failed."

        if "timed out" in message:
            return "The media provider connection timed out."

        return "Media download failed. Please check the URL."

    @staticmethod
    def _base_opts() -> dict:
        """Common options for media extraction and downloading."""

        return {
            'quiet': True,
            'no_warnings': False,

            'restrictfilenames': True,

            # Download reliability.
            'concurrent_fragment_downloads': 4,
            'socket_timeout': 20,
            'extractor_retries': 2,
            'retries': 3,
            'fragment_retries': 3,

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

        # A transport error can still be retried by yt-dlp.
        if d.get("status") != "error":
            self.progress_hook.hook(d)

    async def start(self) -> None:
        """Publish a job only after closing yt-dlp and verifying each output."""
        def run():
            self.save_dir.mkdir(parents=True, exist_ok=True)
            if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
                raise OutputError("FFmpeg and FFprobe are required on the server.")
            options = self._base_opts()
            options.update({
                "format": self.format_id,
                "outtmpl": str(self.save_dir / "item-%(autonumber)05d.%(ext)s"),
                "merge_output_format": "mp4/webm/mkv",
                "noplaylist": not self.is_playlist,
                "playlistend": 50 if self.is_playlist else 1,
                "progress_hooks": [self._progress_callback],
                "skip_unavailable_fragments": False,
                "ignoreerrors": False,
                "continuedl": True,
                "overwrites": False,
            })
            if self.embed_subs:
                options.update(writesubtitles=True, subtitleslangs=["en"],
                               postprocessors=[{"key": "FFmpegEmbedSubtitle"}])
            outputs = []
            with CookieManager.apply_cookie_options(options, self.cookie_path), \
                    yt_dlp.YoutubeDL(options) as ydl:
                ydl.add_post_processor(FinalPaths(ydl, outputs), when="after_move")
                metadata = ydl.extract_info(self.url, download=True)
            self.progress_hook.status = "processing"
            if not outputs:
                raise OutputError("No final media file found.")
            verified = []
            seen = set()
            for path, title in outputs:
                if self._cancel_flag:
                    raise DownloadCancelled()
                if path in seen:
                    raise OutputError("Duplicate output path.")
                seen.add(path)
                verified.append(inspect_file(
                    self.save_dir, path, title, len(verified),
                    self.format_id == DEFAULT_MEDIA_FORMAT
                ))
            return metadata, verified

        try:
            metadata, files = await asyncio.to_thread(run)
            if self._cancel_flag:
                raise DownloadCancelled()
            self._metadata = metadata
            self._completed_files = files
            self.progress_hook.status = "completed"
        except DownloadCancelled:
            self.progress_hook.status = "cancelled"
        except Exception as exc:
            if self._cancel_flag:
                self.progress_hook.status = "cancelled"
                return
            message = str(exc) if isinstance(exc, OutputError) else self._friendly_error(exc)
            logger.error("Media job %s: %s", self.job_id, message)
            self._error = self.progress_hook.error = message
            self.progress_hook.status = "error"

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

        if snap["status"] == "completed":
            prog_percent = 100.0
        else:
            prog_percent = min(99.0, prog_percent)
        name = "Media download"

        if self._metadata:
            name = self._metadata.get(
                'title',
                name
            )

        return MediaJob(
            id=self.job_id,
            name=name or "Media download",
            files_available=bool(self._completed_files),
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