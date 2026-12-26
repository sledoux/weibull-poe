"""Writes the made-up characters in tests/data, so tests do not need anyone's real build. Run again after a new PoB version."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.pob import Pob

OUT = Path(__file__).resolve().parent.parent / "tests" / "data"
LUA = r"""
return function(b)
  newBuild()
  build.configTab.input.enemyIsBoss = "Pinnacle"
  local spec = build.spec
  for id, c in pairs(spec.tree.classes) do if c.name == b.class then spec:SelectClass(id) end end
  for id, c in pairs(spec.curClass.classes) do if c.name == b.ascendancy then spec:SelectAscendClass(id) end end
  build.characterLevel, build.characterLevelAutoMode = b.level, false
  local left = b.points
  for _, name in ipairs(b.notables) do
    local best, have
    for _, n in pairs(spec.nodes) do
      have = have or n.dn == name and n.alloc  -- on the way to an earlier one
      if n.dn == name and n.path and not n.alloc and (not best or #n.path < #best.path) then best = n end
    end
    if not best and not have then error("no notable " .. name) end
    if have then
    elseif #best.path <= left then left = left - #best.path; spec:AllocNode(best) else error(name .. " needs " .. #best.path .. ", left " .. left) end
  end
  for slot, raw in pairs(b.items) do
    local item = new("Item"):Item(raw)
    if not item.base then error("bad item " .. slot) end
    item:NormaliseQuality(); item:BuildModList()
    build.itemsTab:AddItem(item, true); build.itemsTab.slots[slot]:SetSelItemId(item.id)
  end
  for _, text in ipairs(b.skills) do build.skillsTab:PasteSocketGroup(text) end
  for _, group in ipairs(build.skillsTab.socketGroupList) do
    for _, gem in ipairs(group.gemList) do if not gem.gemData then error("no gem " .. gem.nameSpec) end end
  end
  build.mainSocketGroup = 1
  build.buildFlag = true; runCallback("OnFrame")
  return build:SaveDB("code")
end
"""


def rare(base, *lines, name="Test Thing", quality=20):
    return "\n".join(["Rarity: RARE", name, base, f"Quality: {quality}", "Item Level: 82", "Implicits: 0", *lines])


RES = ["+38% to Fire Resistance", "+38% to Cold Resistance", "+38% to Lightning Resistance"]
ES_GEAR = {
    "Helmet": rare("Ancestral Tiara", "+70 to maximum Energy Shield", "80% increased Energy Shield", "+90 to maximum Life", *RES[:2]),
    "Body Armour": rare("Vile Robe", "+80 to maximum Energy Shield", "100% increased Energy Shield", "+100 to maximum Life", *RES[1:]),
    "Gloves": rare("Vaal Gloves", "+40 to maximum Energy Shield", "80% increased Energy Shield", "+80 to maximum Life", RES[0], RES[2]),
    "Boots": rare("Sandsworn Sandals", "+40 to maximum Energy Shield", "30% increased Movement Speed", "+80 to maximum Life", *RES[:2]),
    "Ring 1": rare("Sapphire Ring", "+60 to maximum Life", RES[0], RES[2], quality=0),
    "Belt": rare("Heavy Belt", "+100 to maximum Life", "+30 to Strength", RES[1], quality=0),
}
ES_GEAR["Amulet"] = rare("Stellar Amulet", "+150 to Intelligence", "+60 to maximum Life", RES[2], quality=0)
WAND = rare("Withered Wand", "60% increased Spell Damage", "20% increased Cast Speed", quality=0)
BIG_WAND = rare("Withered Wand", "110% increased Spell Damage", "28% increased Cast Speed", "+4 to Level of all Spell Skills", quality=0)
EVASION = {
    "Helmet": rare("Freebooter Cap", "90% increased Evasion Rating", "+90 to maximum Life", *RES[:2]),
    "Body Armour": rare("Slipstrike Vest", "100% increased Evasion Rating", "+110 to maximum Life", *RES[1:]),
    "Gloves": rare("Polished Bracers", "80% increased Evasion Rating", "+80 to maximum Life", RES[0], RES[2]),
    "Boots": rare("Drakeskin Boots", "30% increased Movement Speed", "+80 to maximum Life", *RES[:2]),
    "Amulet": rare("Stellar Amulet", "+150 to Dexterity", "+60 to maximum Life", RES[2], quality=0),
}
ARMOUR = {
    "Helmet": rare("Imperial Greathelm", "90% increased Armour", "+90 to maximum Life", *RES[:2]),
    "Body Armour": rare("Warlord Cuirass", "100% increased Armour", "+110 to maximum Life", *RES[1:]),
    "Gloves": rare("Massive Mitts", "80% increased Armour", "+80 to maximum Life", RES[0], RES[2]),
    "Boots": rare("Tasalian Greaves", "30% increased Movement Speed", "+80 to maximum Life", *RES[:2]),
    "Belt": rare("Heavy Belt", "+100 to maximum Life", "+30 to Strength", RES[1], quality=0),
    "Amulet": rare("Stellar Amulet", "+100 to Strength", "+60 to maximum Life", RES[2], quality=0),
}
BUILDS = {
    # Three of the same kind: "mine" is mediocre all round, the others are better in one direction each.
    "spark-mine": dict(**{"class": "Sorceress"}, ascendancy="Stormweaver", level=90, points=60, notables=["Raw Power", "Pure Energy", "Open Mind"],
        items=ES_GEAR | {"Weapon 1": WAND}, skills=["Spark 18/0  1\nPierce I 1/0  1\n"]),
    "spark-offence": dict(**{"class": "Sorceress"}, ascendancy="Stormweaver", level=95, points=70,
        notables=["Raw Power", "Practiced Signs", "Breath of Lightning", "Critical Overload"],
        items=ES_GEAR | {"Weapon 1": BIG_WAND}, skills=["Spark 20/0  1\nLightning Attunement 1/0  1\n"]),
    "spark-defence": dict(**{"class": "Sorceress"}, ascendancy="Stormweaver", level=95, points=70,
        notables=["Pure Energy", "Melding", "Dampening Shield", "Practiced Signs"],
        items=ES_GEAR | {"Weapon 1": WAND, "Body Armour": rare("Vile Robe", "+90 to maximum Energy Shield", "200% increased Energy Shield", "+150 to maximum Life", *RES)},
        skills=["Spark 18/0  1\nPierce I 1/0  1\n"]),
    "bow": dict(**{"class": "Ranger"}, ascendancy="Deadeye", level=90, points=60, notables=["Honed Instincts", "Careful Aim", "Blur"],
        items=EVASION | {"Weapon 1": rare("Gemini Bow", "Adds 60 to 110 Physical Damage", "150% increased Physical Damage", "20% increased Attack Speed")},
        skills=["Lightning Arrow 19/0  1\n"]),
    "dot": dict(**{"class": "Witch"}, ascendancy="Lich", level=90, points=60, notables=["Raw Destruction", "Entropy", "Pure Energy"],
        items=ES_GEAR | {"Weapon 1": WAND}, skills=["Essence Drain 19/0  1\n", "Contagion 19/0  1\n"]),
    "minion": dict(**{"class": "Witch"}, ascendancy="Infernalist", level=90, points=60, notables=["Raw Destruction", "Living Death", "Power of the Dead"],
        items=ES_GEAR | {"Weapon 1": rare("Hallowed Sceptre", "60% increased Spirit", "Allies in your Presence deal 60% increased Damage", quality=0)},
        skills=["Skeletal Arsonist 19/0  1\n", "Skeletal Sniper 19/0  1\n"]),
    "slam": dict(**{"class": "Warrior"}, ascendancy="Titan", level=90, points=70, notables=["Brutal", "Relentless", "Devastation", "Smash", "Sturdy Metal"],
        items=ARMOUR | {"Weapon 1": rare("Ruination Maul", "Adds 60 to 110 Physical Damage", "150% increased Physical Damage", "+4 to Level of all Melee Skills")},
        skills=["Earthquake 19/0  1\n", "Hammer of the Gods 19/0  1\n"]),
    "quarterstaff": dict(**{"class": "Monk"}, ascendancy="Invoker", level=90, points=60, notables=["Flow Like Water", "Essence of the Storm", "Mindful Awareness"],
        items=EVASION | {"Weapon 1": rare("Striking Quarterstaff", "Adds 60 to 110 Physical Damage", "150% increased Physical Damage", "20% increased Attack Speed"),
                         "Amulet": rare("Stellar Amulet", "+115 to Dexterity", "+100 to Intelligence", RES[2], quality=0)},
        skills=["Tempest Flurry 19/0  1\n"]),
    "crossbow": dict(**{"class": "Mercenary"}, ascendancy="Witchhunter", level=90, points=60, notables=["Remorseless", "Battle-hardened", "Specialised Shots"],
        items=ARMOUR | {"Weapon 1": rare("Siege Crossbow", "Adds 60 to 110 Physical Damage", "150% increased Physical Damage", "20% increased Attack Speed"),
                        "Ring 1": rare("Emerald Ring", "+30 to Dexterity", "+60 to maximum Life", RES[0], quality=0)},
        skills=["Armour Piercing Rounds 19/0  1\n"]),
}


LOOK = r"""
return function(class)
  newBuild()
  local spec, out = build.spec, {}
  for id, c in pairs(spec.tree.classes) do if c.name == class then spec:SelectClass(id) end end
  for _, c in pairs(spec.curClass.classes) do out[#out + 1] = "ASC " .. tostring(c.name) end
  for _, n in pairs(spec.nodes) do
    if n.type == "Notable" and n.path and not n.ascendancyName and #n.path <= 12 then
      out[#out + 1] = string.format("%02d %s: %s", #n.path, n.dn, table.concat(n.sd, " | "))
    end
  end
  table.sort(out)
  return table.concat(out, "\n")
end
"""

if __name__ == "__main__":
    pob = Pob()
    if sys.argv[1:2] == ["look"]:
        for c in sys.argv[2:]: print("==", c); print(pob.lua.execute(LOOK)(c))
        sys.exit()
    make = pob.lua.execute(LUA)
    for name, b in BUILDS.items():
        if sys.argv[1:] and name not in sys.argv[1:]: continue
        xml = make(pob.table(b)).encode("latin-1")
        (OUT / f"{name}.xml").write_bytes(xml)
        print(name, len(xml))
