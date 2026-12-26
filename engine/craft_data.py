"""Reads items and the modifiers they can get from Path of Building, and edits item text affix by affix."""
import re
from collections import Counter
from dataclasses import dataclass, field

from .crafting import Affix, Item, Mod

LUA = r"""
local out = {}
local function list_mod(mod)
  local lines, tags, hashes = {}, {}, {}
  for i, l in ipairs(mod) do lines[i] = l end
  for i, t in ipairs(mod.modTags or {}) do tags[i] = t end
  for hash, ls in pairs(mod.tradeHashes or {}) do if ls[1] and ls[1] ~= "" then hashes[#hashes + 1] = { tostring(hash), ls[1] } end end
  return { side = mod.type, group = mod.group, level = mod.level, lines = lines, tags = tags, hashes = hashes }
end
-- Can ordinary crafting put it on this base? As Item:GetModSpawnWeight, without what only the Genesis Tree makes.
local function can_roll(base, mod)
  for i, key in ipairs(mod.weightKey) do
    if base.tags[key] then return mod.weightVal[i] > 0 and not key:match("^genesis_tree") end
  end
  return false
end
local ESSENCE_SHIELD = { buckler = "Buckler", targe = "Targe", crest = "CrestShield" }
function out.read(raw)
  local item = new("Item"):Item(raw)
  if not item.base then return nil end
  local function list(mod, id)
    local m = list_mod(mod)
    m.listed = item.affixes and item.affixes[id] ~= nil or false
    return m
  end
  local base, pools, affixes = item.base, {}, {}
  for source, mods in pairs({ Item = item.affixes or {}, Desecrated = data.itemMods.Desecrated, Bloodmarked = data.itemMods.Bloodmarked, Corruption = data.itemMods.Corruption }) do
    local ids = {}
    for id, mod in pairs(mods) do
      if mod.type and can_roll(base, mod) then ids[id] = list(mod, id) end
    end
    pools[source] = ids
  end
  for side, l in pairs({ Prefix = item.prefixes, Suffix = item.suffixes }) do
    for _, a in ipairs(l) do
      local mod = a.modId and a.modId ~= "None" and item.affixes and item.affixes[a.modId]
      if mod then
        local m = list(mod, a.modId)
        m.id, m.side, m.fractured, m.crafted, m.desecrated = a.modId, side, a.fractured, a.crafted, a.desecrated
        affixes[#affixes + 1] = m
      end
    end
  end
  local class = base.type
  if class == "Staff" then class = base.subType or class end
  if class == "Shield" then
    class = "TowerShield"
    for tag, name in pairs(ESSENCE_SHIELD) do if base.tags[tag] then class = name end end
  end
  local tags, essences, emotions = {}, {}, {}
  for t in pairs(base.tags) do tags[#tags + 1] = t end
  for _, e in pairs(data.essences) do
    local mod = e.mods[class] and ((item.affixes or {})[e.mods[class]] or data.itemMods.Exclusive[e.mods[class]])
    if mod and mod.type then essences[#essences + 1] = { name = e.name, id = e.mods[class], mod = list(mod, e.mods[class]) } end
  end
  if base.type == "Jewel" then
    local radius = (base.subType and base.subType:match("Radius")) and true or false
    for _, colour in ipairs({ "Ruby", "Emerald", "Sapphire", "Diamond" }) do
      if item.baseName:match(colour) then
        for _, e in pairs(data.emotions) do
          for _, id in pairs(e.radiusJewel == radius and e.mods[colour] or {}) do
            local mod = data.itemMods.Jewel[id]
            if mod then emotions[#emotions + 1] = { name = e.name, id = id, mod = list(mod, id) } end
          end
        end
      end
    end
  end
  local runes = {}
  if base.socketLimit then
    for _, r in ipairs(build.itemsTab:GetValidRunesForItem(item)) do
      if r.name ~= "None" and not r.isSocketBound and not r.limit and (r.req or 0) <= build.characterLevel then runes[#runes + 1] = r.name end
    end
  end
  local anoint
  for _, l in ipairs(item.enchantModLines or {}) do
    local name = l.line:match("^Allocates (.+)$")
    local node = name and build.spec.tree.notableMap[name:lower()]
    if node and node.recipe then anoint = node.recipe end
  end
  return { base = item.baseName, type = base.type, tags = tags, level = item.itemLevel or 0, rarity = item.rarity,
    fixed = (item.corrupted or item.mirrored or item.sanctified) and true or false, quality = item.quality or 0,
    maxQuality = base.quality or 0, sockets = item.itemSocketCount or 0, socketLimit = base.socketLimit or 0, runes = item.runes,
    options = runes, catalyst = item.catalyst or 0, catalystQuality = item.catalystQuality or 0, affixes = affixes, pools = pools,
    essences = essences, emotions = emotions, anoint = anoint, weapon = base.weapon and true or false, armour = base.armour and true or false }
end
function out.unread(line)
  local mods, extra = modLib.parseMod(line)
  return not mods or #mods == 0 or (extra and extra:match("%S")) and true or false
end
return out
"""
FLAG = re.compile(r"\{[^}]*\}")
NUMBER = re.compile(r"[+-]?(\(-?[\d.]+-+[\d.]+\)|[\d.]*\d)")


def shape(line):
    """A modifier line without its numbers, to match an item's line with the modifier it came from."""
    return NUMBER.sub("#", FLAG.sub("", line)).strip().lower()


@dataclass
class Worn:
    """An item split into what crafting changes (its affix lines) and what it does not (`head`, `tail`)."""
    slot: str
    head: list
    tail: list
    lines: dict                 # {index in item.affixes: item text lines}
    marks: dict                 # {index in item.affixes: PoB's "Prefix: <id>" line, if it has one}
    item: Item                  # corrupted is also set for mirrored and sanctified items
    info: dict = field(repr=False)
    mods: dict = field(repr=False)  # {source: [Mod]}
    essences: list = field(repr=False)   # (name, Mod)
    emotions: list = field(repr=False)

    def text(self, affixes, head=None):
        """Item text with these affixes: ones it already has keep their rolls, new ones roll the middle."""
        old = {id(a): i for i, a in enumerate(self.item.affixes)}
        head, out, marks = head or self.head, [], []
        for a in affixes:
            i = old.get(id(a))
            out += self.lines[i] if i is not None else mod_lines(a.mod)
            mark = self.marks.get(i) if i is not None else f"{a.mod.side}: {{range:0.5}}{a.mod.id}" if a.mod.listed else None
            if mark: marks.append(mark)
        # Without these lines PoB would guess again which modifiers the text stands for.
        if self.item.rarity in ("RARE", "MAGIC"):
            marks = ["Crafted: true"] + sorted(marks) + ["Prefix: None"] * (not any(m.startswith("Prefix") for m in marks))
        at = next((i for i, l in enumerate(head) if l.startswith(("Catalyst: ", "Item Level: "))), len(head))
        return "\n".join(head[:at] + marks + head[at:] + out + self.tail)


def mod_lines(mod, roll=0.5):
    return [f"{{tags:{','.join(sorted(mod.tags))}}}{{{mod.side.lower()}}}{'' if mod.listed else '{custom}'}{{range:{roll}}}{l}" for l in mod.lines]


def show(mod):
    return " / ".join(l.replace("{0:+%}%", "#%") for l in mod.lines)  # a number PoB leaves unfilled


class Reader:
    def __init__(self, finder):
        from .free_fixes import plain
        self.plain, self.lua = plain, finder.pob.lua.execute(LUA)

    def _mod(self, id_, m, source="Item"):
        listed = lambda v: tuple(v) if isinstance(v, list) else ()
        return Mod(id_, m["side"], m["group"], m["level"], listed(m["lines"]), frozenset(listed(m["tags"])), source,
                   tuple(tuple(h) for h in listed(m["hashes"])), bool(m.get("listed")))

    def unread(self, line):
        return bool(self.lua.unread(re.sub(r"\((-?[\d.]+)-+[\d.]+\)", r"\1", FLAG.sub("", line))))

    def read(self, slot, raw):
        """A Worn, or None if it cannot be taken apart safely."""
        got = self.lua.read(raw)
        if got is None: return None
        info = self.plain(got)
        as_dict = lambda v: v if isinstance(v, dict) else {}
        pools = {s: [self._mod(i, m, s) for i, m in sorted(as_dict(ms).items())] for s, ms in info.pop("pools").items()}
        rows = [l for l in raw.replace("\r", "").split("\n") if l.strip()]
        at = next((i for i, l in enumerate(rows) if l.startswith("Implicits: ")), None)
        if at is None: return None
        first = at + 1 + int(rows[at].split(": ")[1])
        head = [l for l in rows[:first] if not re.match(r"(Crafted: |Prefix: |Suffix: |Unique ID: )", l)]
        body = rows[first:]
        tail = [l for l in body if l in ("Corrupted", "Mirrored", "Sanctified")]
        body = [l for l in body if l not in tail]
        if info["rarity"] not in ("RARE", "MAGIC"): body, tail = [], body + tail  # nothing on it can be crafted
        affixes, lines, marks, left = [], {}, {}, Counter(range(len(body)))
        named = [l for l in rows[:first] if l.startswith(("Prefix: ", "Suffix: "))]
        for a in info.pop("affixes") or []:
            mod, mine = self._mod(a["id"], a), []
            for template in mod.lines:
                i = next((i for i in sorted(left) if shape(body[i]) == shape(template) and "{custom}" not in body[i]), None)
                if i is None: break
                mine.append(i); del left[i]
            if len(mine) != len(mod.lines): return None  # two modifiers share a line
            lines[len(affixes)] = [body[i] for i in mine]
            marks[len(affixes)] = next((l for l in named if FLAG.sub("", l).endswith(": " + a["id"])), None)
            affixes.append(Affix(mod, *(bool(a.get(k)) for k in ("fractured", "crafted", "desecrated"))))
        unlisted = sorted((m for ms in pools.values() for m in ms if not m.listed and m.lines), key=lambda m: -len(m.lines))
        while left:  # modifiers PoB keeps as plain text, such as desecrated-only ones
            i, shapes = min(left), {shape(body[n]): n for n in sorted(left, reverse=True)}
            side = next((s for s in ("Prefix", "Suffix") if f"{{{s.lower()}}}" in body[i]), None)
            if not side: return None
            mod = next((m for m in unlisted if m.side == side and shape(body[i]) in map(shape, m.lines) and all(shape(l) in shapes for l in m.lines)), None)
            mine = [shapes[shape(l)] for l in mod.lines] if mod else [i]
            for n in mine: left.pop(n, None)
            lines[len(affixes)] = [body[n] for n in mine]
            affixes.append(Affix(mod or Mod(body[i], side, body[i], 0, (FLAG.sub("", body[i]),)),
                                 *(f"{{{k}}}" in body[i] for k in ("fractured", "crafted", "desecrated"))))
        extra = lambda key: [(e["name"], self._mod(e["id"], e["mod"])) for e in info.pop(key) or []]
        item = Item(info["level"], info["rarity"], tuple(affixes), info["type"] == "Jewel", info["fixed"])
        essences, emotions = extra("essences"), extra("emotions")
        return Worn(slot, head, tail, lines, marks, item, info, pools, essences, emotions)
