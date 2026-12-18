"""Preview and remove only terminal, managed jobs. Never scan the torrent tree."""
import re
import time
import uuid
from pathlib import Path
from . import access, transfers as t


def media_paths(job):
    from media_routes import DOWNLOAD_DIR
    root = DOWNLOAD_DIR.resolve()
    try:
        if str(uuid.UUID(job.id)) != job.id:
            return None
        folder = root / job.id
        if folder.is_symlink() or Path(job.save_path).resolve() != folder:
            return None
        files = list(folder.iterdir()) if folder.exists() else []
        if any(p.is_symlink() or not p.is_file() or not re.fullmatch(
                r"item-\d{5}(?:\.[A-Za-z0-9_-]+)+", p.name) for p in files):
            return None
        return folder, files
    except (ValueError, RuntimeError, OSError):
        return None


def cleanup(media, owner, include_ready, selection=None):
    if not owner:
        raise t.Problem("Browser marker unavailable. Reload this page.")
    preview = selection is None
    result = dict(keys=[], bytes=0, skipped=0)
    with t.lock:
        if any(j.state in ("running", "queued") and j.kind in ("Tool","Archive","Import")
               for j in t.jobs.values()):
            raise t.Problem("Wait for running or queued file tools to finish.")
        for key,j in list(t.jobs.items()):
            ref = "studio:"+key+":"+j.state
            if not preview and ref not in selection:
                continue
            expired = j.expires and j.expires <= time.time()
            if j.state not in ("failed","cancelled","ready","removed","archived"):
                continue
            if not expired and (access.created.get(key) != owner or (j.state=="ready" and not include_ready)):
                continue
            try:
                size = sum(p.stat().st_size for p in (j.part,j.file) if p.is_file())
                if not preview:
                    j.remove()
                    t.jobs.pop(key,None)
                    access.created.pop(key,None)
                    for token, info in list(t.shares.items()):
                        if info[0]==key:
                            t.shares.pop(token,None)
                result["keys"].append(ref)
                result["bytes"] += size
            except OSError:
                result["skipped"] += 1
    changed = False
    for key,job in list(media.completed_jobs.items()) if media else ():
        ref = "media:"+key+":"+job.state
        if not preview and ref not in selection:
            continue
        if key in media.jobs or key != job.id or access.created.get(key) != owner:
            continue
        if job.state not in ("error","cancelled") and not (include_ready and job.state=="completed"):
            continue
        paths = media_paths(job)
        if paths is None:
            result["skipped"] += 1
            continue
        folder, files = paths
        try:
            size = sum(p.stat().st_size for p in files)
            if not preview:
                for p in files:
                    p.unlink()
                if folder.exists():
                    folder.rmdir()
                media.completed_files.pop(key,None)
                media.completed_jobs.pop(key,None)
                access.created.pop(key,None)
                changed = True
            result["keys"].append(ref)
            result["bytes"] += size
        except OSError:
            result["skipped"] += 1
    if changed:
        media._save_state()
    return result
