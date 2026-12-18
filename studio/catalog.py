"""Read-only references to completed downloads, rechecked whenever opened."""
from pathlib import Path
from types import SimpleNamespace
from . import transfers as t

SUPPORTED = t.MEDIA - {".txt", ".json", ".jpg", ".png", ".zip"}


class Catalog:
    def __init__(self, media, torrents, torrent_root):
        self.media = media
        self.torrents = torrents
        self.root = torrent_root

    def entries(self, kind, key):
        manager = self.media if kind == "media" else self.torrents
        if not manager or (kind == "torrent" and key in manager.torrents):
            return
        entry = manager.completed_files.get(key)
        if not entry:
            return
        if kind == "media":
            from media_routes import DOWNLOAD_DIR
            root = DOWNLOAD_DIR.resolve() / key
            if root.parent != DOWNLOAD_DIR.resolve() or root.is_symlink():
                return
        else:
            root = Path(self.root).resolve()
        for f in entry.get("files", []):
            try:
                path = Path(f["absolute_path"]).absolute()
                if path.suffix.lower() not in SUPPORTED or not path.is_relative_to(root):
                    continue
                if path.resolve() != path or not path.is_file():
                    continue
                size = path.stat().st_size
                if not size or size != f["size"]:
                    continue
                name = Path(f["relative_path"]).name
                if Path(name).suffix.lower() != path.suffix.lower():
                    continue
                yield SimpleNamespace(id=f'{kind}:{key}:{int(f["index"])}',
                                      name=name, size=size, file=path)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                continue

    def list(self):
        for kind, manager in (("media", self.media), ("torrent", self.torrents)):
            if manager:
                for key in list(manager.completed_files):
                    for item in self.entries(kind, key):
                        yield dict(id=item.id, name=item.name, size=item.size, kind=kind)

    def resolve(self, ref):
        if ":" not in ref:
            return t.asset(ref)
        parts = ref.split(":")
        if len(parts) == 3 and parts[0] in ("media", "torrent"):
            for item in self.entries(*parts[:2]):
                if item.id == ref:
                    return item
        raise t.Problem("Download no longer available. Refresh the file list.")
