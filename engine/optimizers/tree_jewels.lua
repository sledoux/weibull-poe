-- What tree_jewels.py needs from PoB: the tree as a graph, jewel affixes, unique jewels, and trying/applying
-- one change that refunds points, takes others (each with its point kind), picks attributes and sockets jewels.
local fight = ... -- engine/fight.lua
local tj = {}
local MID = 0.5 -- every rolled value is assumed to be an average roll

local function reads(line)
  local mods, extra = modLib.parseMod(line)
  return mods and #mods > 0 and not extra
end
local function rolled(line) return itemLib.applyRange(line, MID, 1) end

---- Trying and applying ----------------------------------------------------------------------

local function plain(out)
  local t = {}
  for k, v in pairs(out or {}) do if type(v) == "number" or type(v) == "boolean" then t[k] = v end end
  return t
end
-- Same as calculate() in api.lua, which cannot be reached from here.
local function calculate(override)
  local calcs = build.calcsTab.calcs
  local env = calcs.initEnv(build, "CALCULATOR", override)
  calcs.perform(env)
  local out = env.player.output
  if fight.on() then
    local dps, run = fight.measure(override)
    out.FightDPS = dps
    for i, ally in ipairs(run.allies) do out["AllyLife" .. i] = ally.life end
  end
  return plain(out), plain(out.Minion)
end

local function parse(raw)
  local item = new("Item"):Item(raw)
  if not item.base or item.type ~= "Jewel" then error("PoB cannot parse jewel") end
  item:NormaliseQuality(); item:BuildModList()
  return item
end
local function free_id()
  local id = 1
  while build.itemsTab.items[id] do id = id + 1 end
  return id
end
-- Put jewels in sockets without rebuilding the tree. Returns a function that puts everything back.
local function socket(jewels)
  local tab, spec, undo = build.itemsTab, build.spec, {}
  for _, j in ipairs(jewels) do
    local slot, id = tab.sockets[j.socket], 0
    if j.raw ~= "" then
      local item = parse(j.raw)
      id = free_id()
      item.id = id; tab.items[id] = item
    end
    undo[#undo + 1] = { slot, slot.selItemId, spec.jewels[j.socket], id }
    slot.selItemId = id; spec.jewels[j.socket] = id
  end
  return function(keepItems)
    for i = #undo, 1, -1 do
      local slot, sel, old, id = unpack(undo[i])
      slot.selItemId = sel; spec.jewels[slot.nodeId] = old
      if id > 0 and not keepItems then tab.items[id] = nil end
    end
  end
end

local chosen = {} -- attribute nodes with an attribute picked, as PoB makes them
local function with_attribute(id, attribute)
  local key = id .. ":" .. attribute
  if not chosen[key] then
    local spec = build.spec
    local old = spec.hashOverrides[id]
    spec:SwitchAttributeNode(id, attribute)
    chosen[key] = spec.hashOverrides[id]
    spec.hashOverrides[id] = old
  end
  return chosen[key]
end
-- {remove = {ids}, add = {{id=, mode=, attribute=}}, jewels = {{socket=, raw=}}} -> override for a calculation
function tj.try(change)
  local spec, override = build.spec, { addNodes = {}, removeNodes = {} }
  for _, id in ipairs(change.remove) do override.removeNodes[spec.nodes[id]] = true end
  for _, a in ipairs(change.add) do
    local from, node = a.attribute > 0 and with_attribute(a.id, a.attribute) or spec.nodes[a.id], {}
    for k, v in pairs(from) do node[k] = v end
    setmetatable(node, { __index = from }) -- PoB nodes inherit fields from the shared tree
    node.allocMode = a.mode
    override.addNodes[node] = true
  end
  local back = socket(change.jewels)
  local ok, player, minion = pcall(calculate, override)
  back()
  if not ok then error(player, 0) end
  return player, minion
end

-- A weapon-set point is paid for once for both sets, so a set using fewer than the other has points to spare.
function tj.points()
  local used, _, _, _, one, two, three = build.spec:CountAllocNodes()
  local most = math.max(one, two, three)
  local cost, cap = used - one - two - three + most, most
  if cost >= build.characterLevel - 1 + build.maxWeaponSets then cap = math.max(cap, build.maxWeaponSets) end
  return { cost = cost, cap = cap, most = most, used = { one, two, three } }
end
function tj.apply(change)
  local spec, tab, before = build.spec, build.itemsTab, tj.points()
  for _, id in ipairs(change.remove) do if not spec.nodes[id].alloc then return false end end
  local removed = {}
  for _, id in ipairs(change.remove) do removed[id] = true end
  for _, a in ipairs(change.add) do if spec.nodes[a.id].alloc and not removed[a.id] then return false end end
  local undo = spec:CreateUndoState()
  for _, id in ipairs(change.remove) do
    spec.hashOverrides[id] = nil
    spec:DeallocSingleNode(spec.nodes[id])
  end
  local back = socket(change.jewels)
  local wanted = {}
  for _, a in ipairs(change.add) do
    local node = spec.nodes[a.id]
    node.alloc, node.allocMode = true, a.mode
    spec.allocNodes[a.id] = node
    if a.attribute > 0 then spec:SwitchAttributeNode(a.id, a.attribute) end
  end
  for id in pairs(spec.allocNodes) do wanted[id] = true end
  spec:BuildAllDependsAndPaths()
  local after = tj.points()
  local ok = after.cost <= before.cost and after.most <= math.max(before.cap, before.most)
  for id in pairs(wanted) do
    local n = spec.allocNodes[id]
    ok = ok and n ~= nil and (n.connectedToStart ~= false or #n.intuitiveLeapLikesAffecting > 0)
  end
  if not ok then back(); spec:RestoreUndoState(undo) end
  return ok
end

---- The tree ---------------------------------------------------------------------------------

local function takeable(node)
  return (node.type == "Normal" or node.type == "Notable" or node.type == "Keystone" or node.type == "Socket")
    and not node.ascendancyName and not node.isFreeAllocate and not node.isGrantedPassive
    and not node.isOnlyWeaponSet and not node.unlockConstraint and not node.variantRequirement
    and not node.isMultipleChoice and not node.isMultipleChoiceOption and not node.isMultipleChoiceVariant
    and not node.sinister and not node.containJewelSocket and not node.charmSocket
end
local function ids_in(radius)
  local list = {}
  for id in pairs(radius or {}) do list[#list + 1] = id end
  return list
end
function tj.tree()
  local spec, out = build.spec, {}
  local index = { Strength = 1, Dexterity = 2, Intelligence = 3 }
  for id, node in pairs(spec.nodes) do
    local main = not node.ascendancyName or node.type == "AscendClassStart"
    if main and node.type ~= "Mastery" and (node.alloc or #node.linked > 0) then
      local lines, unread, links = {}, {}, {}
      local i, sd = 1, node.sd or {}
      while sd[i] do
        local line = sd[i]
        if not reads(line) and sd[i + 1] and reads(line .. " " .. sd[i + 1]) then i = i + 1; line = line .. " " .. sd[i] end -- wrapped
        lines[#lines + 1] = line
        if not reads(line) then unread[#unread + 1] = line end
        i = i + 1
      end
      for i, other in ipairs(node.linked) do links[i] = other.id end
      out[#out + 1] = { id = id, name = node.dn or node.name, type = node.type, lines = lines, unread = unread,
        links = links, alloc = node.alloc or false, mode = node.allocMode or 0, attribute = node.isAttribute or false,
        chosen = index[node.dn] or 0, takeable = takeable(node) or false,
        leaps = #(node.intuitiveLeapLikesAffecting or {}) > 0 }
    end
  end
  return out
end
function tj.weapon_set() return build.calcsTab.calcs.initEnv(build, "CALCULATOR").weaponSet end
function tj.radius(id, index) -- nodes near a socket or keystone
  local node = build.spec.tree.nodes[id]
  return ids_in(node.nodesInRadius and node.nodesInRadius[index])
end
function tj.keystone(name)
  local node = build.spec.tree.keystoneMap[name]
  return node and node.id
end
function tj.class_start(name) return build.spec.tree.classStartNodeNameMap[name] end
function tj.sinister(count)
  local ids = {}
  for i, n in ipairs(build.spec:ResolveGrantedPassiveNodes({ type = "SinisterJewelSockets", count = count })) do ids[i] = n.id end
  return ids
end

---- Jewels -----------------------------------------------------------------------------------

-- Jewels in the allocated sockets, and the same jewel without each of its lines.
function tj.equipped()
  local out = {}
  for id, slot in pairs(build.itemsTab.sockets) do
    local node = build.spec.allocNodes[id]
    if node and not node.charmSocket then
      local item = build.itemsTab.items[slot.selItemId]
      local info = { socket = id, slot = slot.slotName, basic = node.containJewelSocket or false, sinister = node.sinister or false, lines = {}, without = {} }
      if item then
        info.name, info.raw, info.quality, info.unique = item.name, item:BuildRaw(), item.catalystQuality or 0, item.rarity == "UNIQUE"
        info.radius = item.jewelRadiusIndex or 0
        info.title = item.title or item.name
        for i, m in ipairs(item.explicitModLines) do
          info.lines[i] = itemLib.formatModLine(m) and itemLib.applyRange(m.line, m.range or 1, m.valueScalar or 1) or m.line
          local copy = new("Item"):Item(info.raw)
          table.remove(copy.explicitModLines, i)
          copy:BuildModList()
          info.without[i] = copy:BuildRaw()
        end
      end
      out[#out + 1] = info
    end
  end
  return out
end
-- Lines about a kind of skill the build does not have ("Offerings have...") lose nothing.
function tj.pointless(line)
  local env = build.calcsTab.calcs.initEnv(build, "CALCULATOR")
  for _, word in ipairs({ "Offering", "Banner", "Totem", "Herald", "Curse", "Mark", "Warcry" }) do
    local kind = SkillType[word] or SkillType["Applies" .. word] or SkillType["Summons" .. word]
    if kind and line:find("%f[%a]" .. word) then
      for _, skill in ipairs(env.player.activeSkillList) do
        if skill.skillTypes[kind] then return false end
      end
      return true
    end
  end
  return false
end

local BASES = { "Ruby", "Emerald", "Sapphire" }
-- Affixes that can appear, with the bases that roll them. Lines PoB cannot read are never worth proposing.
function tj.affixes()
  local tags = {}
  for _, prefix in ipairs({ "", "Time-Lost " }) do
    for _, name in ipairs(BASES) do tags[prefix .. name] = data.itemBasesByName[prefix .. name][1].tags end
  end
  local out = {}
  for id, mod in pairs(data.itemMods.Jewel) do
    local bases, read = {}, true
    for _, line in ipairs(mod) do read = read and reads(rolled(line)) end
    for base, has in pairs(tags) do
      for i, key in ipairs(mod.weightKey) do
        if has[key] then
          if mod.weightVal[i] > 0 then bases[#bases + 1] = base end
          break
        end
      end
    end
    if read and #bases > 0 and (mod.type == "Prefix" or mod.type == "Suffix") then
      local lines = {}
      for i, line in ipairs(mod) do lines[i] = line end
      out[#out + 1] = { id = id, type = mod.type, group = mod.group, level = mod.level, bases = bases, lines = lines, nodeType = mod.nodeType or 0 }
    end
  end
  table.sort(out, function(a, b) return a.id < b.id end)
  return out
end
local CATALYSTS = { "Flesh", "Neural", "Carapace", "Uul-Netol's", "Xoph's", "Tul's", "Esh's", "Chayula's", "Reaver", "Sibilant", "Skittering", "Adaptive", "Necrotic" }
-- A rare jewel with these affixes at the given rolls (0-1). With quality, the catalyst that lifts the most valuable ones.
function tj.rare(base, ids, weights, rolls, quality)
  local lines = {}
  for i, id in ipairs(ids) do
    local mod = data.itemMods.Jewel[id]
    for _, line in ipairs(mod) do
      lines[#lines + 1] = "{tags:" .. table.concat(mod.modTags, ",") .. "}{" .. mod.type:lower() .. "}{range:" .. rolls[i] .. "}" .. line
    end
  end
  local function text(catalyst)
    return "Rarity: RARE\nWanted Jewel\n" .. base .. "\n" .. (catalyst and "Catalyst: " .. catalyst .. "\nCatalystQuality: " .. quality .. "\n" or "")
      .. (base:find("^Time%-Lost") and "Radius: Small\n" or "") .. "Implicits: 0\n" .. table.concat(lines, "\n")
  end
  local best, most, name = text(), 0, nil
  if quality > 0 then
    for _, catalyst in ipairs(CATALYSTS) do
      local raw, sum = text(catalyst), 0
      for i, m in ipairs(new("Item"):Item(raw).explicitModLines) do if (m.valueScalar or 1) > 1 then sum = sum + (weights[i] or 0) end end
      if sum > most then best, most, name = raw, sum, catalyst end
    end
  end
  return best, name
end

-- Unique jewels: lines they always have, and lines that depend on which version drops, by group.
function tj.uniques()
  local out = {}
  local function add(raw)
    local item = new("Item"):Item("Rarity: UNIQUE\n" .. raw)
    if not item.base or item.type ~= "Jewel" then return end
    local u = { name = item.title, base = item.baseName, limit = item.limit or 0, fixed = {}, options = {}, unread = {}, radius = raw:match("\nRadius: ([^\n]+)") or "",
      corrupted = item.corrupted or false, timeless = item.base.subType == "Timeless",
      picks = 1 + (item.hasAltVariant and 1 or 0) + (item.hasAltVariant2 and 1 or 0) + (item.hasAltVariant3 and 1 or 0) }
    local newest = item.versionList and #item.versionList
    -- Older uniques mark versions as variants called "Current" and "Pre ...".
    local oldStyle
    for i, name in ipairs(item.variantList or {}) do if name == "Current" then oldStyle = i end end
    for _, kind in ipairs({ "enchantModLines", "implicitModLines", "explicitModLines" }) do
      for _, m in ipairs(item[kind]) do
        local line, variants = rolled(m.line), {}
        if line ~= "" and (not newest or not m.versionList or m.versionList[newest]) then
          for v in pairs(m.variantList or {}) do variants[#variants + 1] = v end
          if oldStyle and #variants > 0 then
            if m.variantList[oldStyle] then u.fixed[#u.fixed + 1] = line end
          elseif #variants == 0 then
            u.fixed[#u.fixed + 1] = line
          else
            local groups = {}
            for g in pairs(m.variantGroupList or { [0] = true }) do groups[#groups + 1] = g end
            table.sort(groups); table.sort(variants)
            u.options[#u.options + 1] = { line = line, variant = variants[1], name = item.variantList[variants[1]], groups = groups, read = reads(line) or false }
          end
          if not reads(line) and not line:find("^Only affects Passives in") then u.unread[#u.unread + 1] = line end
        end
      end
    end
    out[#out + 1] = u
  end
  for _, raw in ipairs(data.uniques.jewel) do add(raw) end
  for _, raw in ipairs(data.uniques.generated) do
    local bases = data.itemBasesByName[raw:match("^[^\n]+\n([^\n]+)")]
    if bases and bases[1] and bases[1].type == "Jewel" then add(raw) end
  end
  return out
end
function tj.radius_of(raw) return parse(raw).jewelRadiusIndex end
-- Skills in the build, to skip "+1 to Level of all X Skills" for skills it does not use.
function tj.skills()
  local names = {}
  for _, g in ipairs(build.skillsTab.socketGroupList) do
    for _, gem in ipairs(g.gemList) do if gem.gemData and not gem.gemData.grantedEffect.support then names[#names + 1] = gem.gemData.name end end
  end
  return names
end

return tj
