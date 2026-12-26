local fight = ... -- engine/fight.lua
local api = {}
local function plain(out)
  local t = {}
  for k, v in pairs(out or {}) do
    if type(v) == "number" or type(v) == "boolean" then t[k] = v end
  end
  return t
end
-- PoB does not calculate these lines, and would call a build that relies on them short of Strength.
local IGNORES = {
  ["Ignore Strength Requirements of main hand Weapon"] = function(r) return r.source == "Item" and r.sourceItem.base.weapon and r.sourceSlot:find("^Weapon 1") end,
  ["Ignore Strength Requirements to equip Melee Weapons and Melee Skills"] = function(r)
    if r.source == "Item" then local w = r.sourceItem.base.weapon and build.data.weaponTypeInfo[r.sourceItem.base.type]; return w and w.melee end
    return r.source == "Gem" and r.sourceGem.gemData and r.sourceGem.gemData.tags.melee
  end,
}
local function ignore_requirements(env)
  for _, item in pairs(env.player.itemList or {}) do
    for _, l in ipairs(item.explicitModLines or {}) do
      local ignored = IGNORES[l.line]
      if ignored and item:CheckModLineVariant(l) then
        for i, r in ipairs(env.requirementsTable or {}) do
          if (r.Str or 0) > 0 and ignored(r) then env.requirementsTable[i] = setmetatable({ Str = 0 }, { __index = r }) end
        end
      end
    end
  end
end
local seen_calcs
function api.load(xml)
  loadBuildFromXML(xml, "import")
  local calcs = build.calcsTab.calcs
  if calcs ~= seen_calcs then
    local perform = calcs.perform
    calcs.perform = function(env, ...) ignore_requirements(env); return perform(env, ...) end
    seen_calcs = calcs
    build.calcsTab:BuildOutput()
  end
  local out = build.calcsTab.mainOutput
  return plain(out), plain(out.Minion)
end

local function calculate_main(override)
  local env = build.calcsTab.calcs.initEnv(build, "CALCULATOR", override)
  build.calcsTab.calcs.perform(env)
  return env
end
local function calculate(override)
  local env = calculate_main(override)
  if fight.on() then
    local dps, run = fight.measure(override)
    env.player.output.FightDPS = dps
    for i, ally in ipairs(run.allies) do env.player.output["AllyLife" .. i] = ally.life end
  end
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
    tab.slots[slot]:SetSelItemId(id)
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
    tab.slots[slot]:SetSelItemId(id)
  end
  for _, id in ipairs(added) do tab.items[id] = nil end
  if not ok then error(env, 0) end
  local out = env.player.output
  return plain(out), plain(out.Minion), dropped
end

local function result(env)
  local out = env.player.output
  return plain(out), plain(out.Minion)
end

-- Switch on whole-fight damage: from here every what-if also reports FightDPS and each companion's life.
function api.start_fight(options) fight.start(options) end
function api.fight_details() return fight.details() end
function api.fight_uncounted() return fight.uncounted() end

-- Undo point for the tree, equipped items and gems.
function api.save()
  local saved = { tree = build.spec:CreateUndoState(), slots = {}, gems = {} }
  for name, slot in pairs(build.itemsTab.slots) do saved.slots[name] = slot.selItemId end
  for g, group in ipairs(build.skillsTab.socketGroupList) do
    saved.gems[g] = { display = group.displayGemList, enabled = group.enabled }
    for i, gem in ipairs(group.gemList) do saved.gems[g][i] = { gem = gem, copy = copyTable(gem, true) } end
  end
  return saved
end
function api.restore(saved)
  local tab, list = build.itemsTab, build.skillsTab.socketGroupList
  for name, id in pairs(saved.slots) do
    if tab.slots[name].selItemId ~= id then tab.slots[name]:SetSelItemId(id) end
  end
  build.spec:RestoreUndoState(saved.tree)
  for g = #list, 1, -1 do
    local group, old = list[g], saved.gems[g]
    if not old then list[g] = nil else
      for i = #group.gemList, 1, -1 do group.gemList[i] = nil end
      for i, s in ipairs(old) do
        for k in pairs(s.gem) do s.gem[k] = nil end
        for k, v in pairs(s.copy) do s.gem[k] = v end
        group.gemList[i] = s.gem
      end
      group.enabled = old.enabled
      group.displayGemList = old.display
    end
  end
end

---- Passive tree ----------------------------------------------------------------------------

local function node_info(node)
  local lines = {}
  for i, line in ipairs(node.sd or {}) do lines[i] = line end
  local unread = false
  for _, line in ipairs(lines) do
    local mods, extra = modLib.parseMod(line)
    if not mods or #mods == 0 or extra then unread = true end
  end
  return { id = node.id, name = node.dn or node.name, type = node.type, lines = lines, unread = unread,
    attribute = node.isAttribute or false }
end
-- Ascendancy, sockets and special nodes are left alone: they are not simple refundable points.
local function ordinary(node)
  return (node.type == "Normal" or node.type == "Notable" or node.type == "Keystone")
    and not node.ascendancyName and not node.isFreeAllocate and not node.isGrantedPassive
    and not node.isOnlyWeaponSet and not node.unlockConstraint and not node.variantRequirement
    and not node.isMultipleChoice and not node.isMultipleChoiceOption and not node.isMultipleChoiceVariant
    and #(node.intuitiveLeapLikesAffecting or {}) == 0
end
local function branch(node)
  local list = {}
  for _, dep in ipairs(node.depends) do
    if not ordinary(dep) or (dep.allocMode or 0) ~= (node.allocMode or 0) then return nil end
    list[#list + 1] = dep
  end
  return list
end
-- Points of kind `mode` (0 = normal, 1-3 = weapon set) that can be refunded without orphaning others.
function api.removals(maxPoints)
  local set, found = calculate_main().weaponSet, {}
  for _, node in pairs(build.spec.allocNodes) do
    local mode = node.allocMode or 0
    if ordinary(node) and (mode == 0 or mode == set) then
      local list = branch(node)
      if list and #list <= maxPoints then
        local infos = {}
        for i, n in ipairs(list) do infos[i] = node_info(n) end
        found[#found + 1] = { id = node.id, mode = mode, nodes = infos }
      end
    end
  end
  return found
end
-- One breadth-first pass per point kind, with the same rules as PassiveSpec:GetAllocationPath.
function api.additions(maxPoints)
  local spec, set, found = build.spec, calculate_main().weaponSet, {}
  for _, mode in ipairs({ 0, set }) do
    local prev, depth, queue = {}, {}, {}
    for _, node in pairs(spec.allocNodes) do
      if spec:CanPathThroughAllocMode(mode, node) and not node.ascendancyName and node.type ~= "Mastery" and not node.unlockConstraint then
        depth[node] = 0; queue[#queue + 1] = node
      end
    end
    local at = 1
    while queue[at] do
      local node = queue[at]; at = at + 1
      if depth[node] < maxPoints then
        for _, other in ipairs(node.linked) do
          if not depth[other] and not other.alloc and ordinary(other) and not (mode > 0 and other.type == "Keystone") then
            depth[other] = depth[node] + 1; prev[other] = node; queue[#queue + 1] = other
            if not other.isAttribute then
              local infos, cur = {}, other
              while prev[cur] do infos[#infos + 1] = node_info(cur); cur = prev[cur] end
              found[#found + 1] = { id = other.id, mode = mode, root = cur.id, nodes = infos }
            end
          end
        end
      end
    end
  end
  return found
end
-- What-if for losing one node only, ignoring whether the rest stays connected.
function api.without_node(id)
  return result(calculate({ removeNodes = { [build.spec.nodes[id]] = true } }))
end
-- What-if for refunding branches and allocating a path; attribute nodes on the path count as empty.
function api.try_passives(removeIds, addIds, mode)
  local spec, override, old = build.spec, { addNodes = {}, removeNodes = {} }, {}
  for _, id in ipairs(removeIds) do
    for _, dep in ipairs(spec.nodes[id].depends) do override.removeNodes[dep] = true end
  end
  for _, id in ipairs(addIds) do
    local node = spec.nodes[id]
    old[node] = node.allocMode or 0
    node.allocMode = mode
    override.addNodes[node] = true
  end
  local ok, env = pcall(calculate, override)
  for node, m in pairs(old) do node.allocMode = m end
  if not ok then error(env, 0) end
  return result(env)
end
-- Really change the tree. Returns points used (normal, set 1, 2, 3), or nil and undoes an illegal change.
local function points()
  local used, _, _, _, one, two, three = build.spec:CountAllocNodes()
  return { used, one, two, three }
end
function api.apply_passives(removeIds, addId, mode)
  local spec = build.spec
  local undo, before = spec:CreateUndoState(), points()
  for _, id in ipairs(removeIds) do
    if spec.nodes[id].alloc then spec:DeallocNode(spec.nodes[id]) end
  end
  local node = spec.nodes[addId]
  local path = spec:GetAllocationPath(node, mode)
  local ok = path ~= nil
  if ok then
    local oldMode = spec.allocMode
    spec.allocMode = mode
    spec:AllocNode(node, path)
    spec.allocMode = oldMode
    local after = points()
    for i = 1, 4 do ok = ok and after[i] <= before[i] end
    for _, n in pairs(spec.allocNodes) do ok = ok and n.connectedToStart ~= false end
  end
  if not ok then spec:RestoreUndoState(undo) end
  return ok
end

---- Runes and item quality ------------------------------------------------------------------

local function equipped(slot)
  return build.itemsTab.items[build.itemsTab.slots[slot].selItemId]
end
local function editable(item)
  return item and not item.corrupted and not item.mirrored and not item.sanctified
end
function api.item_info(slot)
  local item = equipped(slot)
  if not item then return nil end
  local info = { name = item.name, editable = editable(item) or false, quality = item.quality or 0,
    maxQuality = item.base.quality or 0, runes = {}, options = {} }
  if not editable(item) then return info end
  for i = 1, item.itemSocketCount or 0 do info.runes[i] = item.runes[i] or "None" end
  if #info.runes == 0 then return info end
  for _, rune in ipairs(build.itemsTab:GetValidRunesForItem(item)) do
    if rune.name ~= "None" and not rune.isSocketBound and (rune.req or 0) <= build.characterLevel then
      info.options[#info.options + 1] = { name = rune.name, type = rune.type, limit = rune.limit, lines = rune.lines }
    end
  end
  return info
end
-- Text of the equipped item with some sockets and/or quality changed.
function api.edited_item(slot, runes, quality)
  local item = new("Item"):Item(equipped(slot):BuildRaw())
  if quality then item.quality = quality end
  if runes then
    for i, name in ipairs(runes) do item.runes[i] = name end
    item:UpdateRunes()
  end
  item:BuildModList()
  return item:BuildRaw()
end
-- Really equip an item, in an empty slot too. The item it replaces stays in the build's item list.
function api.apply_item(slot, raw)
  local tab, item = build.itemsTab, new("Item"):Item(raw)
  if not item.base then error("PoB cannot parse item for " .. slot) end
  item:NormaliseQuality(); item:BuildModList()
  local id = 1
  while tab.items[id] do id = id + 1 end
  item.id = id
  tab.items[id] = item
  tab.slots[slot]:SetSelItemId(id)
end

---- Support gems ----------------------------------------------------------------------------

local function group_at(index) return build.skillsTab.socketGroupList[index] end
local function families(effect)
  local t = {}
  for _, f in ipairs(effect.gemFamily or {}) do t[f] = true end
  return t
end
-- Supports in every skill whose damage counts, with what else could go in each socket.
function api.supports()
  local env, out = calculate_main(), {}
  for groupIndex, group in ipairs(build.skillsTab.socketGroupList) do
    local skill
    for _, s in ipairs(env.player.activeSkillList) do if s.socketGroup == group then skill = skill or s end end
    if skill and (group.includeInFullDPS or groupIndex == build.mainSocketGroup) then
      local current, options, seen = {}, {}, {}
      for i, gem in ipairs(group.gemList) do
        if gem.gemData and gem.gemData.grantedEffect.support then
          local fams = {}
          for f in pairs(families(gem.gemData.grantedEffect)) do fams[#fams + 1] = f end
          current[#current + 1] = { index = i, name = gem.nameSpec, families = fams, description = gem.gemData.grantedEffect.description }
        end
      end
      for id, gem in pairs(build.data.gems) do
        local effect = gem.grantedEffect
        if effect.support and not effect.isLineage and not effect.legacy and not effect.fromItem and not effect.fromTree
          and not effect.hidden and not seen[gem.name] and calcLib.canGrantedEffectSupportActiveSkill(effect, skill) then
          seen[gem.name] = true
          local fams = {}
          for f in pairs(families(effect)) do fams[#fams + 1] = f end
          options[#options + 1] = { id = id, name = gem.name, families = fams, description = effect.description }
        end
      end
      out[#out + 1] = { group = groupIndex, skill = group.gemList[1] and group.gemList[1].nameSpec, current = current, options = options }
    end
  end
  return out
end
local function swap_support(groupIndex, index, gemId)
  local group, gem = group_at(groupIndex), build.data.gems[gemId]
  local old = group.gemList[index]
  group.gemList[index] = { level = gem.naturalMaxLevel, quality = 0, count = 1, enabled = true, enableGlobal1 = true,
    enableGlobal2 = true, gemId = gemId, nameSpec = gem.name, skillId = gem.grantedEffectId }
  build.skillsTab:ProcessSocketGroup(group)
  return group, old
end
function api.try_support(groupIndex, index, gemId)
  local display = group_at(groupIndex).displayGemList
  local group, old = swap_support(groupIndex, index, gemId)
  local ok, env = pcall(calculate)
  group.gemList[index] = old
  group.displayGemList = display
  if not ok then error(env, 0) end
  return result(env)
end
function api.without_support(groupIndex, index)
  local gem = group_at(groupIndex).gemList[index]
  local was = gem.enabled
  gem.enabled = false
  local ok, env = pcall(calculate)
  gem.enabled = was
  if not ok then error(env, 0) end
  return result(env)
end
function api.apply_support(groupIndex, index, gemId) swap_support(groupIndex, index, gemId) end

return api
