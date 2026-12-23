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

API = r"""
local api = {}
local function plain(out)
  local t = {}
  for k, v in pairs(out or {}) do
    if type(v) == "number" or type(v) == "boolean" then t[k] = v end
  end
  return t
end
function api.load(xml)
  loadBuildFromXML(xml, "import")
  local out = build.calcsTab.mainOutput
  return plain(out), plain(out.Minion)
end

local function calculate()
  local env = build.calcsTab.calcs.initEnv(build, "CALCULATOR")
  build.calcsTab.calcs.perform(env)
  return env
end
function api.item_in_slot(slot)
  local it = build.itemsTab.items[build.itemsTab.slots[slot].selItemId]
  return it and it:BuildRaw()
end
-- Equip changes = { [slot] = raw item text, or false to empty it } together, calculate, restore.
-- PoB's own override shortcut is avoided: it takes one slot at a time and ignores Giant's Blood
-- granted by items. Third result: whether the off-hand had to come off to make the set legal.
function api.equip(changes)
  local tab = build.itemsTab
  local set, restore, added = tab.activeItemSet, {}, {}
  local function put(slot, id)
    if restore[slot] == nil then restore[slot] = tab.slots[slot].selItemId end
    tab.slots[slot].selItemId = id
    set[slot].selItemId = id
  end
  local ok, env, dropped = pcall(function()
    local nextId = -1
    for slot, raw in pairs(changes) do
      if not tab.slots[slot] then error("unknown slot " .. slot) end
      local id = 0
      if raw then
        local item = new("Item"):Item(raw)
        if not item.base then error("PoB cannot parse item for " .. slot) end
        item:NormaliseQuality(); item:BuildModList()
        id = nextId; nextId = nextId - 1
        item.id = id; tab.items[id] = item; added[#added + 1] = id
        if slot ~= "Weapon 2" and not tab:IsItemValidForSlot(item, slot, set) then
          error("item does not fit " .. slot)
        end
      end
      put(slot, id)
    end
    local env, dropped = calculate(), false
    local off = tab.items[tab.slots["Weapon 2"].selItemId]
    if off then
      local flags = {
        giantsBlood = env.modDB:Flag(nil, "GiantsBlood"),
        instrumentsOfPower = env.modDB:Flag(nil, "InstrumentsOfPower"),
        lordOfTheWilds = env.modDB:Flag(nil, "LordOfTheWilds"),
        arcaneArchery = env.modDB:Flag(nil, "ArcaneArchery"),
      }
      if not tab:IsItemValidForSlot(off, "Weapon 2", set, flags) then
        put("Weapon 2", 0); env = calculate(); dropped = true
      end
    end
    return env, dropped
  end)
  for slot, id in pairs(restore) do
    tab.slots[slot].selItemId = id; set[slot].selItemId = id
  end
  for _, id in ipairs(added) do tab.items[id] = nil end
  if not ok then error(env, 0) end
  local out = env.player.output
  return plain(out), plain(out.Minion), dropped
end
return api
"""


class Pob:
    def __init__(self):
        self.dir = find_pob()
        os.chdir(self.dir)  # PoB opens its data files relative to src/
        self.lua = luajit21.LuaRuntime(unpack_returned_tuples=True, encoding="latin-1")
        self.lua.globals().HEADLESS_DIR = HEADLESS.as_posix()
        self.lua.execute(BOOT)
        self.lua.execute('dofile("HeadlessWrapper.lua")')
        self.api = self.lua.execute(API)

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
