"""The builds a player has added: one file each, theirs in the builds folder and others' in builds/top."""
import hashlib, re
from pathlib import Path


def tag(xml, key):
    m = re.search(rb'<Build [^>]*\b' + key + rb'="([^"]*)"', xml)
    return m[1].decode("utf-8", "replace") if m else "unknown"


def kind(xml):
    """Ascendancy, or the class before there is one."""
    return next((t for t in (tag(xml, b"ascendClassName"), tag(xml, b"className")) if t not in ("None", "unknown", "")), "unknown")


def save(xml, folder):
    """The new file, or None if this build is already there."""
    path = file_for(xml, folder)
    if path.exists(): return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(xml)
    return path


def file_for(xml, folder):
    name = re.sub(r"[^\w-]+", "-", f"{kind(xml)}-{tag(xml, b'level')}")[:60]
    return Path(folder) / f"{name}-{hashlib.sha256(xml).hexdigest()[:6]}.xml"


class Library:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()

    def _list(self, folder, prefix):
        files = sorted(folder.glob("*.xml"), key=lambda p: -p.stat().st_mtime) if folder.is_dir() else []
        return [{"id": prefix + p.name, "label": f"{kind(x)}, level {tag(x, b'level')}", "file": p.stem, "saved": p.stat().st_mtime}
                for p in files for x in [p.read_bytes()] if b"<PathOfBuilding2" in x[:500]]

    def mine(self): return self._list(self.folder, "")
    def top(self): return self._list(self.folder / "top", "top/")

    def _path(self, id_):
        """Only files that are listed: an id is never used as a path."""
        return next((self.folder / b["id"] for b in self.mine() + self.top() if b["id"] == id_), None)

    def read(self, id_):
        path = self._path(id_)
        return path.read_bytes() if path else None

    def add(self, xml, where):
        """Its id. A build that was there already, under any name, moves to the front instead of being saved twice."""
        folder, prefix = (self.folder / "top", "top/") if where == "top" else (self.folder, "")
        for b in self._list(folder, prefix):
            if (self.folder / b["id"]).read_bytes() == xml:
                (self.folder / b["id"]).touch()
                return b["id"]
        return prefix + save(xml, folder).name

    def remove(self, id_):
        """Forgets another player's build. Your own files are never deleted."""
        path = self._path(id_)
        if not path or not id_.startswith("top/"): return False
        path.unlink()
        return True
