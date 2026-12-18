from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import httpx
from yt_dlp.extractor.tiktok import TikTokIE, TikTokVMIE
from media_engine import tiktok_links as links
from media_engine.ytdlp_source import YtDlpSource
from studio.catalog import Catalog
from studio.transfers import Problem

SHORT = "https://vt.tiktok.com/ZSGQxAhdD/"
SAMPLE = "https://www.tiktok.com/@sample/video/1234567890123456789"


class Repairs(TestCase):
    def test_redirect(self):
        self.assertTrue(TikTokVMIE.suitable(SHORT))
        with patch.object(httpx, "stream") as get:
            get.return_value.__enter__.return_value = httpx.Response(302, headers={"Location": SAMPLE+"?share=1"})
            target, supported = links.prepare(SHORT)
            self.assertTrue(supported and TikTokIE.suitable(target))
            self.assertEqual(target, SAMPLE)
            self.assertFalse(get.call_args.kwargs["follow_redirects"])

    def test_redirect_boundaries(self):
        with patch.object(httpx, "stream") as get:
            self.assertFalse(links.prepare(SHORT.replace(".com/", ".com.example/"))[1])
            get.assert_not_called()
            get.return_value.__enter__.return_value = httpx.Response(302, headers={"Location":"https://example.com/"})
            self.assertEqual(links.prepare(SHORT), (SHORT, True))
            get.return_value.__enter__.return_value = httpx.Response(429)
            with self.assertRaisesRegex(ValueError, "429"):
                links.prepare(SHORT)

    def test_format_choice(self):
        import yt_dlp
        with yt_dlp.YoutubeDL({"format":links.BEST,"quiet":True}) as ydl:
            result=ydl.process_ie_result(dict(id="test", title="sample", extractor="TikTok",
                extractor_key="TikTok", webpage_url=SAMPLE, formats=[
                dict(format_id="progressive", url="https://example.org/sample.mp4",ext="mp4",height=720,acodec="aac",vcodec="avc1"),
                dict(format_id="silent", url="https://example.org/silent.mp4",ext="mp4",height=1080,acodec="none",vcodec="avc1")
            ]),download=False)
            self.assertEqual(result["format_id"],"progressive")

    def test_login_message(self):
        message = "ERROR: [TikTok] This post may not be comfortable for some audiences. Log in for access."
        self.assertIn("requires login", YtDlpSource._friendly_error(Exception(message), SHORT))

    def test_metadata(self):
        with patch("media_engine.ytdlp_source.yt_dlp.YoutubeDL") as ydl:
            ydl.return_value.__enter__.return_value.extract_info.return_value = dict(
                title="🎵", uploader=None, subtitles=None,
                formats=[dict(format_id="1", ext="mp4", format_note=None)])
            self.assertEqual(YtDlpSource.probe(SAMPLE).formats[0].format_note, "")
        self.assertIn("TikTok", YtDlpSource._friendly_error(Exception("HTTP Error 403"), SHORT))

    def test_catalog(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            movie = root / "video.mp4"
            movie.write_bytes(b"mp4")
            link = root / "link.mp4"
            link.symlink_to(movie)
            files = [dict(index=i, absolute_path=p, relative_path=p.name, size=3)
                     for i,p in enumerate((movie,link,root/"absent.mp4"))]
            mgr = SimpleNamespace(torrents={}, completed_files={"id":{"files":files}})
            catalog = Catalog(None,mgr,root)
            self.assertEqual(list(catalog.list()),[dict(id="torrent:id:0",kind="torrent",name=movie.name,size=3)])
            mgr.torrents["id"]=True
            self.assertFalse(list(catalog.list()))
            mgr.torrents.clear()
            movie.write_bytes(b"changed")
            with self.assertRaises(Problem):
                catalog.resolve("torrent:id:0")
