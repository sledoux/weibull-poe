-- Items the gear specialist can suggest: bases, affixes and uniques from PoB's data. Reads only; equips nothing.
local gear = {}
local ROLL, SKILL_ROLL = 0.5, 0.9 -- middle rolls; granted skills grow with item level, so a late-game one is near its cap
local ATTRS = { "str", "dex", "int" }
-- Bases that cannot simply be bought and rolled like any other.
local ODD_BASE = { "Modifiers? allowed", "{variant", "gains bonuses from Socketed Items" }

local function rolled(line, at)
  return itemLib.applyRange(line, at or (line:find("^Grants Skill") and SKILL_ROLL or ROLL))
end
local function allowed(item)
  return (item.requirements.level or 0) <= build.characterLevel
end
local function kind(base) return base.type .. (base.subType and ": " .. base.subType or "") end

-- Same quality, sockets and runes as the item being replaced, as far as the new one can take them.
local function dress(item, old)
  if (item.base.quality or 0) > 0 and not ({ Ring = 1, Amulet = 1, Belt = 1 })[item.type] then item.quality = item.base.quality end
  local usual = (item.type == "Body Armour" or item.base.tags.twohand) and 2 or 1
  local count = old and math.min(old.itemSocketCount or 0, usual) or 0
  if count > 0 and (item.itemSocketCount or 0) == 0 and (item.base.socketLimit or 0) > 0 then
    local valid = {}
    for _, rune in ipairs(build.itemsTab:GetValidRunesForItem(item)) do valid[rune.name] = true end
    item.itemSocketCount, item.sockets, item.runes = count, {}, {}
    for i = 1, count do
      item.sockets[i] = { group = i - 1 }
      item.runes[i] = valid[old.runes[i]] and old.runes[i] or "None"
    end
    item:UpdateRunes()
  end
  if item.type == "Amulet" and old then
    for _, l in ipairs(old.enchantModLines) do
      if l.line:find("^Allocates ") then item.enchantModLines[#item.enchantModLines + 1] = l end
    end
  end
  item:BuildModList()
end
local function worn(slot)
  local s = build.itemsTab.slots[slot]
  return s and build.itemsTab.items[s.selItemId]
end
local function lines_of(item)
  local out = {}
  for _, list in ipairs({ "enchantModLines", "implicitModLines", "explicitModLines" }) do
    for i, l in ipairs(item[list]) do
      if item:CheckModLineVariant(l) and l.line ~= "" then
        out[#out + 1] = { list = list, index = i, line = l.range and itemLib.applyRange(l.line, l.range) or l.line,
          unread = l.extra ~= nil or #(l.modList or {}) == 0, bonded = l.bonded or false }
      end
    end
  end
  return out
end

function gear.level() return build.characterLevel end
function gear.worn(slot)
  local item = worn(slot)
  if not item then return nil end
  local runes = {}
  for i = 1, item.itemSocketCount or 0 do runes[i] = item.runes[i] or "None" end
  return { name = item.title or item.name, rarity = item.rarity, base = item.baseName, type = item.type, kind = kind(item.base),
    text = item:BuildRaw(), lines = lines_of(item), runes = runes }
end
function gear.describe(raw)
  local item, runes, anoints = new("Item"):Item(raw), {}, {}
  for i = 1, item.itemSocketCount or 0 do runes[i] = item.runes[i] or "None" end
  for _, l in ipairs(item.enchantModLines) do if l.line:find("^Allocates ") then anoints[#anoints + 1] = l.line end end
  return { type = item.type, kind = kind(item.base), runes = runes, quality = item.quality or 0, anoints = anoints }
end
-- Lines of an item given as text, and the text again with each one left out.
function gear.without_lines(raw)
  local out = {}
  for _, l in ipairs(lines_of(new("Item"):Item(raw))) do
    local item = new("Item"):Item(raw)
    table.remove(item[l.list], l.index)
    l.text = item:BuildRaw()
    out[#out + 1] = l
  end
  return out
end

-- The lines of an item PoB does not calculate. A unique's flavour text looks like one, so there only its real modifiers count.
function gear.unread(raw)
  local item, out, real = new("Item"):Item(raw), {}, nil
  local shape = function(line) return (line:gsub("%([%d%.%-]+%)", "#"):gsub("[%d%.]+", "#"):lower()) end
  if item.rarity == "UNIQUE" then
    for _, list in pairs(data.uniques) do
      for _, text in ipairs(list) do
        if text:match("^%s*([^\n]+)") == item.title then
          real = real or {}
          for l in text:gmatch("[^\n]+") do real[shape(l:gsub("{[^}]*}", ""))] = true end
        end
      end
    end
  end
  for _, l in ipairs(lines_of(item)) do
    if l.unread and (not real or real[shape(l.line)]) then out[#out + 1] = l.line end
  end
  return out
end

-- Blank rare items for a slot, one per base worth looking at. have = attributes the character has to spare.
function gear.bases(slot, types, have)
  local old, out = worn(slot), {}
  for _, typeName in ipairs(types) do
    for listName, list in pairs(build.data.itemBaseLists) do
      if listName == typeName or listName:sub(1, #typeName + 1) == typeName .. ":" then
        local found = {}
        for _, entry in ipairs(list) do
          local b, ok = entry.base, not entry.base.hidden and not entry.base.tags.runeforged and not entry.base.tags.not_for_sale
          for _, p in ipairs(ODD_BASE) do ok = ok and not (b.implicit or ""):find(p) end
          ok = ok and (b.req.level or 0) <= build.characterLevel
          for _, a in ipairs(ATTRS) do ok = ok and (b.req[a] or 0) <= math.max(have[a], old and old.base.req[a] or 0) end
          if ok then
            local power = 0
            for _, k in ipairs({ "Armour", "Evasion", "EnergyShield", "Ward" }) do power = power + (b.armour and b.armour[k] or 0) * (k == "EnergyShield" and 3 or 1) end
            if b.weapon then power = ((b.weapon.PhysicalMin or 0) + (b.weapon.PhysicalMax or 0)) / 2 * (b.weapon.AttackRateBase or 1) end
            found[#found + 1] = { base = b, power = power, label = entry.label }
          end
        end
        table.sort(found, function(a, b)
          if a.power ~= b.power then return a.power > b.power end
          return a.label < b.label
        end)
        local plain = #found > 0 and (found[1].base.armour or found[1].base.weapon)
        for i, f in ipairs(found) do
          -- strongest few, and strong ones with a useful implicit
          if not plain or i <= 2 or (f.base.implicit and i <= 6) or (old and f.base.id == old.base.id) then
            local text = { "Rarity: RARE", "Target", f.base.name, "Implicits: 0" }
            local item = new("Item"):Item(table.concat(text, "\n"))
            item:SetBase(f.base)
            wipeTable(item.implicitModLines); wipeTable(item.explicitModLines)
            local n = 0
            for line in (f.base.implicit or ""):gmatch("[^\n]+") do n = n + 1; text[#text + 1] = rolled(line) end
            text[4] = "Implicits: " .. n
            item = new("Item"):Item(table.concat(text, "\n"))
            dress(item, old)
            if item.base then
              out[#out + 1] = { slot = slot, base = f.base.name, label = f.label, kind = kind(item.base), type = item.type, text = item:BuildRaw() }
            end
          end
        end
      end
    end
  end
  return out
end

-- Can this item go in this slot? The off-hand is the one PoB leaves to its item picker.
local function fits(item, slot)
  local base, tab = item.base, build.itemsTab
  if slot == "Weapon 2" then
    return ((base.tags.onehand or base.tags.twohand or base.armour or base.type == "Quiver")
      and not ({ Helmet = 1, Gloves = 1, Boots = 1, ["Body Armour"] = 1 })[base.type]) and true or false
  end
  return tab:IsItemValidForSlot(item, slot, tab.activeItemSet) and true or false
end
function gear.fits(raw, slot)
  local item = new("Item"):Item(raw)
  return item.base ~= nil and fits(item, slot)
end
-- The item with the usual sockets if it has none yet and can get them. Second result: how many were added.
function gear.socketed(raw)
  local item = new("Item"):Item(raw)
  local want = (item.type == "Body Armour" or item.base.tags.twohand) and 2 or 1
  if item.corrupted or item.mirrored or item.sanctified or (item.itemSocketCount or 0) > 0 or (item.base.socketLimit or 0) < want then return raw, 0 end
  item.itemSocketCount, item.sockets, item.runes = want, {}, {}
  for i = 1, want do item.sockets[i], item.runes[i] = { group = i - 1 }, "None" end
  item:UpdateRunes(); item:BuildModList()
  return item:BuildRaw(), want
end
-- Names of the bases this character could put in a slot, best level first.
function gear.names(slot)
  local out, seen = {}, {}
  for _, b in pairs(build.data.itemBases) do
    local name = b.name
    if name and not seen[name] and not b.hidden and not b.tags.runeforged and not b.tags.not_for_sale and b.type ~= "Flask" and b.type ~= "Charm" and (b.req.level or 0) <= build.characterLevel then
      local item = new("Item"):Item("Rarity: NORMAL\n" .. name .. "\nImplicits: 0")
      if item.base and fits(item, slot) then seen[name] = true; out[#out + 1] = { name = name, level = b.req.level or 0, kind = kind(b),
        needs = { Str = b.req.str or 0, Dex = b.req.dex or 0, Int = b.req.int or 0 } } end
    end
  end
  table.sort(out, function(a, b)
    if a.level ~= b.level then return a.level > b.level end
    return a.name < b.name
  end)
  return out
end
-- A rare of this base without modifiers, with the quality, sockets and runes of what is worn there. nil: unknown base.
function gear.blank(slot, name, level)
  local base = new("Item"):Item("Rarity: NORMAL\n" .. name .. "\nImplicits: 0").base
  if not base then return nil end
  local text, n = { "Rarity: RARE", "New Item", name, "Item Level: " .. level, "Implicits: 0" }, 0
  for line in (base.implicit or ""):gmatch("[^\n]+") do n = n + 1; text[#text + 1] = rolled(line) end
  text[5] = "Implicits: " .. n
  local item = new("Item"):Item(table.concat(text, "\n"))
  if not item.base then return nil end
  dress(item, worn(slot))
  return item:BuildRaw()
end

-- Affixes that can roll on this base for this character: { group, type, tiers = { best first } }.
-- genesis = "minion" or "caster" for those that only Breach's Genesis Tree can give.
function gear.affixes(raw)
  local item, groups, order = new("Item"):Item(raw), {}, {}
  local prefixes = { Prefix = true, Suffix = true }
  for id, mod in pairs(build.data.itemMods.Item) do
    if prefixes[mod.type] and item:GetModSpawnWeight(mod) > 0 and math.floor(mod.level * 0.8) <= build.characterLevel then
      -- one group can hold different stats (each damage type, each skill gem type...): keep those apart
      local hashes = {}
      for h in pairs(mod.tradeHashes or {}) do hashes[#hashes + 1] = tostring(h) end
      table.sort(hashes)
      local key = mod.type .. mod.group .. table.concat(hashes, ",")
      if not groups[key] then
        groups[key] = { group = mod.group, type = mod.type, key = key, tiers = {} }
        order[#order + 1] = groups[key]
      end
      local lines, stats = {}, {}
      for i, line in ipairs(mod) do lines[i] = rolled(line) end
      for hash, text in pairs(mod.tradeHashes or {}) do stats[#stats + 1] = { hash = tostring(hash), low = rolled(table.concat(text, " "), 0) } end
      for _, tag in ipairs(mod.weightKey) do
        if item.base.tags[tag] then groups[key].genesis = tag:match("^genesis_tree_(.+)"); break end
      end
      local tiers = groups[key].tiers
      tiers[#tiers + 1] = { id = id, level = mod.level, name = mod.affix, lines = lines, range = table.concat(mod, "; "), stats = stats }
    end
  end
  for _, g in ipairs(order) do table.sort(g.tiers, function(a, b) return a.level > b.level or a.level == b.level and a.id > b.id end) end
  table.sort(order, function(a, b) return a.key < b.key end)
  return order
end

local parsed
local function every_unique()
  if parsed then return parsed end
  parsed = {}
  for typeName, list in pairs(build.data.uniques) do
    if typeName ~= "race" and typeName ~= "new" then
      for _, raw in ipairs(list) do
        local item = not raw:find("No longer obtainable") and new("Item"):Item(raw, "UNIQUE")
        if item and item.base and not item.base.hidden then parsed[#parsed + 1] = { raw = raw, item = item } end
      end
    end
  end
  return parsed
end
-- Every unique this character can wear in a slot, current versions only, middle rolls.
function gear.uniques(slot)
  local out, old, tab = {}, worn(slot), build.itemsTab
  for _, entry in ipairs(every_unique()) do
    local raw, first = entry.raw, entry.item
    local base = first.base
    if (slot == "Weapon 2" and (base.tags.onehand or base.tags.twohand or base.armour or base.type == "Quiver")
        and not ({ Helmet = 1, Gloves = 1, Boots = 1, ["Body Armour"] = 1 })[base.type]
        or slot ~= "Weapon 2" and tab:IsItemValidForSlot(first, slot, tab.activeItemSet)) and allowed(first)
        and (not first.classRestriction or first.classRestriction:find(build.spec.curClassName, 1, true)) then
      local choices = { false }
      if first.variantList and not first:HasVariantGroups() and not first.hasAltVariant then
        choices = {}
        for i, v in ipairs(first.variantList) do
          if not v:find("Pre %d") and not v:find("^%d") and #choices < 12 then choices[#choices + 1] = i end
        end
      end
      for _, choice in ipairs(choices) do
        local item = new("Item"):Item(raw, "UNIQUE")
        if choice then item.variant = choice end
        for _, l in ipairs(item.implicitModLines) do if l.line:find("^Grants Skill") then l.range = SKILL_ROLL end end
        dress(item, old)
        local text = item:BuildRaw()
        local variant = choice and #choices > 1 and item.variantList[choice] or nil
        out[#out + 1] = { slot = slot, name = item.title, base = item.baseName, type = item.type, kind = kind(item.base), variant = variant,
          several = item:HasVariantGroups() or item.hasAltVariant or false, source = item.source or raw:match("\nSource: ([^\n]+)"), text = text }
      end
    end
  end
  table.sort(out, function(a, b) return a.name .. (a.variant or "") < b.name .. (b.variant or "") end)
  return out
end

-- Trade site ----------------------------------------------------------------------------

function gear.category(slot, raw)
  return (LoadModule("Classes/TradeHelpers").getTradeCategory(slot, new("Item"):Item(raw)))
end
-- Which "explicit.stat_..." ids the trade site knows.
function gear.trade_stats()
  local out = {}
  for _, group in ipairs(LoadModule("Data/TradeSiteStats")) do
    for _, entry in ipairs(group.entries) do out[entry.id] = entry.text end
  end
  return out
end

return gear
