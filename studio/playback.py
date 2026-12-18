"""Read-only playback. Never changes piece priorities, deadlines or torrent state."""
import asyncio
import re
import time
from pathlib import Path
from fastapi import HTTPException
from fastapi.responses import Response, StreamingResponse

MIME = dict(mp4="video/mp4", m4v="video/mp4", webm="video/webm", mkv="video/x-matroska",
            avi="video/x-msvideo", mov="video/quicktime", mp3="audio/mpeg", wav="audio/wav",
            ogg="audio/ogg", flac="audio/flac", m4a="audio/mp4", opus="audio/ogg", aac="audio/aac")


def bounds(value, size):
    if not value:
        return 0, size - 1
    m = re.fullmatch(r"bytes=(\d{0,19})-(\d{0,19})", value.strip(), re.I)
    if not m or not any(m.groups()):
        raise ValueError
    a, b = m.groups()
    start = int(a) if a else max(0, size - int(b))
    end = min(size-1, int(b)) if a and b else size-1
    if not 0 <= start <= end < size:
        raise ValueError
    return start, end


def contiguous(manager, tid, index, start, end):
    """Return the last verified byte, bounded to avoid scanning entire active torrents."""
    handle = manager.torrents.get(tid)
    if handle is None:
        return end if tid in manager.completed_files else start-1
    pos = start
    try:
        info = handle.get_torrent_info()
        if not info:
            return start-1
        limit = min(end+1, start+8*1024*1024)
        for _ in range(256):
            if pos >= limit:
                break
            part = info.map_file(index, pos, 1)
            if isinstance(part, (tuple, list)):
                part = part[0]
            if not handle.have_piece(part.piece):
                break
            remaining = info.piece_length() - part.start
            if remaining <= 0:
                break
            pos = min(limit, pos+remaining)
    except (RuntimeError, AttributeError, IndexError, TypeError, ValueError):
        if tid in manager.completed_files and tid not in manager.torrents:
            return end
    return pos-1


async def play(request, manager, tid, index, root):
    files, _ = manager.get_torrent_files(tid)
    item = next((f for n, f in enumerate(files) if f.get("index", n)==index), None)
    if not item:
        raise HTTPException(404, "Unknown file")
    path = Path(item["absolute_path"]).resolve()
    size = int(item["size"])
    if not path.is_relative_to(Path(root).resolve()) or not path.is_file() or size < 1:
        raise HTTPException(404, "File unavailable")
    mime = MIME.get(path.suffix[1:].lower())
    if not mime:
        raise HTTPException(415, "Unsupported media type")
    headers = {"Accept-Ranges":"bytes","Cache-Control":"private, no-store","X-Content-Type-Options":"nosniff"}
    value = request.headers.get("range")
    try:
        start, end = bounds(value, size)
    except ValueError:
        return Response(status_code=416, headers={**headers,"Content-Range":f"bytes */{size}"})
    deadline = time.monotonic()+10
    while True:
        physical=path.stat().st_size
        if tid in manager.completed_files and tid not in manager.torrents and physical < size:
            return Response(status_code=409,headers=headers)
        ready = min(contiguous(manager, tid, index, start, end),physical-1)
        if ready >= start:
            break
        if time.monotonic() >= deadline or await request.is_disconnected():
            return Response(status_code=503, headers={**headers,"Retry-After":"3"})
        await asyncio.sleep(.25)
    if value:
        end = ready
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    elif ready < end:
        # A non-Range 200 must represent the entire file.
        return Response(status_code=503, headers={**headers,"Retry-After":"3"})
    headers["Content-Length"] = str(end-start+1)
    status = 206 if value else 200
    if request.method=="HEAD":
        return Response(status_code=status, media_type=mime, headers=headers)

    async def body():
        with path.open("rb") as stream:
            stream.seek(start)
            left = end-start+1
            while left:
                data = await asyncio.to_thread(stream.read, min(left, 256*1024))
                if not data:
                    raise IOError("File became unavailable during playback")
                left -= len(data)
                yield data
    return StreamingResponse(body(), status_code=status, media_type=mime, headers=headers)
