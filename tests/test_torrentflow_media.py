"""Offline integration tests using real FFmpeg, FFprobe and yt-dlp."""
import asyncio
import functools
import http.server
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import yt_dlp
from media_engine.final_media import inspect_file, OutputError, safe_name
from media_engine.ytdlp_source import YtDlpSource


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class MediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.job = YtDlpSource("test", "https://example.invalid", None,
                               self.root / "job", False)

    def test_names(self):
        self.assertEqual(safe_name("සිංහල 🎬"), "සිංහල 🎬")
        self.assertLessEqual(len(safe_name("😃" * 200).encode()), 150)
        self.assertNotIn("/", safe_name("../../foo:bar"))
        self.assertEqual(safe_name("CON"), "_CON")

    def test_reject_partial_empty_corrupt_and_outside(self):
        for name in ["a.part", "a.f137.mp4", "empty.mp4", "broken.mp4"]:
            p = self.root / name
            p.write_bytes(b"" if name.startswith("empty") else b"bad")
            with self.assertRaises(OutputError):
                inspect_file(self.root, p, "test", 0, True)
        with self.assertRaises(OutputError):
            inspect_file(self.root / "sub", p, "test", 0, True)

    def test_failed_job(self):
        with patch.object(yt_dlp.YoutubeDL, "extract_info",
                          side_effect=Exception("Sign in to confirm")):
            asyncio.run(self.job.start())
        self.assertEqual(self.job.get_progress().state, "error")
        self.assertFalse(self.job.get_media_files())
        self.assertIn("authentication", self.job.get_progress().error_message)

    def test_no_output(self):
        with patch.object(yt_dlp.YoutubeDL, "extract_info", return_value={}):
            asyncio.run(self.job.start())
        self.assertEqual(self.job.get_progress().state, "error")

    def test_real_merge(self):
        for source, name, codec in [
            ("color=c=blue:s=64x64:r=10", "video.mp4", "libx264"),
            ("sine=frequency=440", "audio.m4a", "aac")
        ]:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i",
                            source, "-t", "0.6", "-c", codec,
                            str(self.root / name)], check=True)
        with self.assertRaises(OutputError):
            inspect_file(self.root, self.root / "video.mp4", "silent", 0, True)
        self.assertEqual(inspect_file(self.root, self.root / "audio.m4a",
                                      "audio", 0, False)["media_type"], "audio")
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0),
            functools.partial(QuietHandler, directory=str(self.root)))
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/"

        def fixture(ydl, *args, **kwargs):
            ydl.params["proxy"] = ""
            return ydl.process_ie_result(dict(
                id="fixture", title="සිංහල 🎬 / demo", extractor="generic",
                extractor_key="Generic", webpage_url=url, formats=[
                    dict(format_id="v", url=url+"video.mp4", ext="mp4",
                         vcodec="avc1", acodec="none", height=64),
                    dict(format_id="a", url=url+"audio.m4a", ext="m4a",
                         vcodec="none", acodec="mp4a")
                ]), download=True)
        with patch.object(yt_dlp.YoutubeDL, "extract_info", fixture):
            asyncio.run(self.job.start())
        self.assertEqual(self.job.get_progress().state, "completed")
        files = self.job.get_media_files()
        self.assertEqual(len(files), 1)
        self.assertIn("🎬", files[0]["relative_path"])
        self.assertEqual(files[0]["media_type"], "video")
        self.assertTrue(files[0]["absolute_path"].endswith(".mp4"))
