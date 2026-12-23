"""Runs Path of Building (PoE2) headless, in-process, through LuaJIT."""
import os
from pathlib import Path
from lupa import luajit21

# From PathOfBuilding-PoE2 v0.27.0 (MIT); PoB's installer leaves these two files out.
HEADLESS = Path(__file__).resolve().parent / "pob_headless"


def find_pob():
    """Folder holding PoB's Launch.lua: $POB_DIR (install or source checkout), else the default install."""
    root = Path(os.environ.get("POB_DIR") or
                Path(os.environ.get("APPDATA", "")) / "Path of Building Community (PoE2)")
    for d in (root, root / "src"):
        if (d / "Launch.lua").is_file():
            return d.resolve()
    raise FileNotFoundError(f"Path of Building (PoE2) not found in {root}; install it or set POB_DIR")


# lua-utf8 is a native DLL bound to PoB's own Lua runtime, so byte-string versions stand in.
# Only text display/number formatting uses it; calculations do not.
BOOT = r"""
package.path = "lua/?.lua;lua/?/init.lua;../runtime/lua/?.lua;../runtime/lua/?/init.lua;" .. package.path
package.preload["lua-utf8"] = function()
  return setmetatable({ next = function(s, i, d) return (i or 1) + (d or 1) end }, { __index = string })
end
arg = arg or {}
-- This is the user's real PoB folder: refuse every write so it is never modified.
local open = io.open
function io.open(path, mode)
  if mode and mode:find("[wa+]") then return nil, "read-only: " .. tostring(path) end
  return open(path, mode)
end
os.remove = function(path) return nil, "read-only: " .. tostring(path) end
os.rename = os.remove
-- Some PoB files start with a "#@" line, which only the standalone interpreter skips.
local headless = { ["HeadlessWrapper.lua"] = true, ["_SimpleGraphic.def.lua"] = true }
function dofile(path)
  local f = assert(io.open(headless[path] and HEADLESS_DIR .. "/" .. path or path, "rb")); local src = f:read("*a"); f:close()
  return assert(loadstring((src:gsub("^#", "--#", 1)), "@" .. path))()
end
"""


class Pob:
    def __init__(self):
        self.dir = find_pob()
        os.chdir(self.dir)  # PoB opens its data files relative to src/
        self.lua = luajit21.LuaRuntime(unpack_returned_tuples=True, encoding="latin-1")
        self.lua.globals().HEADLESS_DIR = HEADLESS.as_posix()
        self.lua.execute(BOOT)
        self.lua.execute('dofile("HeadlessWrapper.lua")')
        here = Path(__file__).parent
        self.fight = self.lua.execute((here / "fight.lua").read_text("utf-8"))
        self.api = self.lua.compile((here / "api.lua").read_text("utf-8"))(self.fight)

    def load(self, xml: bytes):
        """Load a build; returns (player stats, minion stats) from PoB's normal full calculation."""
        player, minion = self.api.load(xml.decode("latin-1"))
        return dict(player), dict(minion)

    def item(self, slot):
        return self.api.item_in_slot(slot)

    def equip(self, changes=None):
        """What-if: {slot: item text or None}. Returns (player, minion, offhand_dropped)."""
        changes = {k: v if v else False for k, v in (changes or {}).items()}
        player, minion, dropped = self.api.equip(self.lua.table_from(changes))
        return dict(player), dict(minion), dropped

    def table(self, value):
        """Convert nested Python dicts/lists to Lua tables."""
        if isinstance(value, dict):
            return self.lua.table_from({k: self.table(v) for k, v in value.items()})
        if isinstance(value, (list, tuple)):
            return self.lua.table_from([self.table(v) for v in value])
        return value
