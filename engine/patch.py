"""Notices a new game patch: PoE2DB's front page lists the versions it has news about. Looked at once a day."""
import json, os, re, time
from pathlib import Path

from .weights import FOLDER, fetch

CHECKED = "1.0.1"   # the game version docs/crafting.md and the planner's rules were checked with
HOURS = 24


def order(version):
    """'1.0.0C' -> (1, 0, 0, 'c'), so versions can be compared."""
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)([a-z]?)", version.lower())
    return (*map(int, m.groups()[:3]), m[4]) if m else (0, 0, 0, "")


def newest(folder=FOLDER, get=fetch):
    """{"version", "since": when it was first seen, "at": when last looked}. version None: unknown, such as offline."""
    path = Path(folder) / "patch.json"
    try: old = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError): old = {"version": None, "since": 0, "at": 0}
    if old["at"] > time.time() - HOURS * 3600: return old
    try: found = re.findall(r"Version[_ ](\d+\.\d+\.\d+[A-Za-z]?)\b", get(""))
    except OSError: return old
    if not found: return old
    version, now = max(found, key=order).lower(), time.time()
    # The first look cannot tell when the patch came, so it does not make older downloads out of date.
    new = {"version": version, "since": old["since"] if version == old["version"] else now if old["version"] else 0, "at": now}
    path.parent.mkdir(exist_ok=True)
    temp = path.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(new), "utf-8"); temp.replace(path)
    return new


def warning(folder=FOLDER, get=fetch):
    """What to tell the player when the game is newer than the crafting rules, else None."""
    version = newest(folder, get)["version"]
    if not version or order(version) <= order(CHECKED): return None
    return (f"The game is now at version {version}, and Weibull's crafting rules were checked with {CHECKED}. Whatever the patch changed "
            "may be wrong here, so check the patch notes before you spend much. Updating Path of Building and Weibull brings the new data.")
