"""Validate only files reported by yt-dlp after all moves and merging."""
import json
import re
import subprocess
import unicodedata
from pathlib import Path

from yt_dlp.postprocessor.common import PostProcessor


class OutputError(Exception):
    pass


def safe_name(title):
    value = unicodedata.normalize("NFC", str(title or "media"))
    value = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]', "_", value)
    value = value.encode("utf8", "ignore")[:150].decode("utf8", "ignore").strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", value):
        value = "_" + value
    return value or "media"


class FinalPaths(PostProcessor):
    def __init__(self, ydl, outputs):
        super().__init__(ydl)
        self.outputs = outputs

    def run(self, info):
        self.outputs.append((info["filepath"], info.get("title")))
        return [], info


def inspect_file(root, path, title, index, require_pair):
    p = Path(path)
    if (p.is_symlink() or p.resolve().parent != root.resolve()
            or not p.is_file() or p.stat().st_size == 0
            or not re.fullmatch(r"\.[a-zA-Z0-9]{1,10}", p.suffix)
            or p.suffix.lower() in {".part", ".tmp", ".ytdl", ".aria2", ".m3u8", ".mpd"}
            or re.search(r"\.f[^.]+$|\.temp$", p.stem)):
        raise OutputError("Missing or unfinished media output.")
    try:
        result = subprocess.run([
            "ffprobe", "-v", "error", "-protocol_whitelist", "file",
            "-show_entries", "stream=codec_type:stream_disposition=attached_pic",
            "-of", "json", str(p.resolve())
        ], check=True, capture_output=True, timeout=30)
        streams = json.loads(result.stdout)["streams"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise OutputError("FFprobe could not verify the output.") from exc
    kinds = {s.get("codec_type") for s in streams
             if not s.get("disposition", {}).get("attached_pic")}
    if require_pair and not {"audio", "video"} <= kinds:
        raise OutputError("The final file is missing video or audio.")
    if not kinds.intersection({"audio", "video"}):
        raise OutputError("No playable media streams found.")
    return {
        "index": index,
        "relative_path": f"{index + 1:03d} - {safe_name(title)}{p.suffix.lower()}",
        "absolute_path": str(p.resolve()),
        "size": p.stat().st_size,
        "media_type": "video" if "video" in kinds else "audio",
    }
