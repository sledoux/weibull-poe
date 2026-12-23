-- Lua side of engine/optimizers/skills.py: what-ifs on whole groups of gems.
local fight = ...
local M = {}
local ATTRIBUTES = { "Str", "Dex", "Int" }
local MAX_SUPPORTS = 5

local function groups() return build.skillsTab.socketGroupList end
local function plain(out)
  local t = {}
  for k, v in pairs(out or {}) do if type(v) == "number" or type(v) == "boolean" then t[k] = v end end
  return t
end
local function calculate_main()
  local env = build.calcsTab.calcs.initEnv(build, "CALCULATOR")
  build.calcsTab.calcs.perform(env)
  return env
end
local function is_support(gem) return gem.gemData and gem.gemData.grantedEffect.support end
local function granted(group) -- by an item, the tree or a weapon type: not a gem the player owns
  local gem = group.gemList[1]
  local data = gem and gem.gemData
  return group.source ~= nil or not data or gem.fromItem or gem.fromTree or data.reqStr + data.reqDex + data.reqInt == 0
end
local function skill_id(group) return group.gemList[1] and group.gemList[1].skillId end

-- Attributes the gems ask for. PoB only counts supports it has already displayed, so what-ifs need their own sum.
local function needs()
  local need, colours = { Str = 0, Dex = 0, Int = 0 }, { 0, 0, 0 }
  for _, group in ipairs(groups()) do
    if group.enabled then
      for _, gem in ipairs(group.gemList) do
        if is_support(gem) then
          local colour = gem.gemData.grantedEffect.color
          if colours[colour] then colours[colour] = colours[colour] + 1 end
        elseif not granted(group) then
          for _, a in ipairs(ATTRIBUTES) do need[a] = math.max(need[a], gem["req" .. a] or 0) end
        end
      end
    end
  end
  for i, a in ipairs(ATTRIBUTES) do need[a] = math.max(need[a], 5 * colours[i]) end
  return need
end

---- Editing groups --------------------------------------------------------------------------

local function new_gem(id, level, quality)
  local gem = build.data.gems[id]
  return { level = level or gem.naturalMaxLevel, quality = quality or 0, count = 1, enabled = true, enableGlobal1 = true,
    enableGlobal2 = true, gemId = id, nameSpec = gem.name, skillId = gem.grantedEffectId }
end
local function copy(gem)
  local t = {}
  for k, v in pairs(gem) do t[k] = v end
  return t
end
local function know_beast(id)
  for _, b in ipairs(build.beastList) do if b == id then return end end
  build.beastList[#build.beastList + 1] = id
end
-- edit = { "supports", group, skill id, { gem ids } } | { "gem", group, skill id, level, quality }
--      | { "beast", group, skill id, minion id } | { "remove", group, skill id } | { "add", gem id, level, quality }
local function perform_edit(edit)
  local list, kind = groups(), edit[1]
  if kind == "add" then
    local gem = new_gem(edit[2], edit[3], edit[4])
    local types = build.data.gems[edit[2]].grantedEffect.skillTypes
    local group = { label = "", enabled = true, gemList = { gem },
      includeInFullDPS = types[SkillType.CreatesMinion] and types[SkillType.HasReservation] or false }
    list[#list + 1] = group
    build.skillsTab:ProcessSocketGroup(group)
    return true
  end
  local group = list[edit[2]]
  if not group or not group.enabled or skill_id(group) ~= edit[3] then return false end
  if kind == "remove" then group.enabled = false; return true end
  local gems = {}
  for i, gem in ipairs(group.gemList) do gems[i] = gem end
  if kind == "supports" then
    local old = {}
    for i = #gems, 1, -1 do
      if is_support(gems[i]) then old[gems[i].gemId] = gems[i]; table.remove(gems, i) end
    end
    for _, id in ipairs(edit[4]) do gems[#gems + 1] = old[id] or new_gem(id) end
  else
    gems[1] = copy(gems[1])
    if kind == "gem" then gems[1].level, gems[1].quality = edit[4], edit[5] else
      know_beast(edit[4])
      gems[1].skillMinion, gems[1].skillMinionCalcs = edit[4], edit[4]
      gems[1].skillMinionSkill, gems[1].skillMinionSkillCalcs = nil, nil
      gems[1].skillMinionSkillStatSetIndexLookup, gems[1].skillMinionSkillStatSetIndexLookupCalcs = nil, nil
      gems[1].nameSpec = "Companion: " .. build.data.minions[edit[4]].name
    end
  end
  group.gemList = gems
  build.skillsTab:ProcessSocketGroup(group)
  return true
end
local function snapshot()
  local saved, beasts = {}, #build.beastList
  for i, g in ipairs(groups()) do
    saved[i] = { group = g, gems = g.gemList, display = g.displayGemList, enabled = g.enabled }
  end
  return function()
    local list = groups()
    for i = #list, #saved + 1, -1 do list[i] = nil end
    for i, s in ipairs(saved) do
      list[i] = s.group
      s.group.gemList, s.group.displayGemList, s.group.enabled = s.gems, s.display, s.enabled
    end
    for i = #build.beastList, beasts + 1, -1 do build.beastList[i] = nil end
  end
end
local function perform_all(edits)
  for _, edit in ipairs(edits) do if not perform_edit(edit) then return false end end
  return true
end
local function shortfall(env, before)
  local need, short = needs(), {}
  for _, a in ipairs(ATTRIBUTES) do
    short[a] = math.max(0, need[a] - math.max(env.player.output[a] or 0, before[a]))
  end
  return short
end
local function unusable(env, edits)
  local wanted = {}
  for _, edit in ipairs(edits) do if edit[1] == "add" then wanted[edit[2]] = true end end
  if next(wanted) then
    for _, skill in ipairs(env.player.activeSkillList) do
      local gem = skill.activeEffect.srcInstance
      if gem and wanted[gem.gemId] and skill.disableReason then return true end
    end
  end
  return false
end

-- Like every what-if, plus each companion's staying power ("AllyTotalEHP<group>", "AllyWeakestTotalEHP<group>") and
-- the main skill's mana cost. The names contain TotalEHP so that worker processes pass them on.
-- Too little Str/Dex/Int or the wrong weapon shows as a higher requirement, which breaks_build rejects.
function M.try(edits)
  local undo, before = snapshot(), needs()
  local calcs, tough = build.calcsTab.calcs, {}
  local perform = calcs.perform
  local ok, env = pcall(function()
    if not perform_all(edits) then error("that skill is no longer there") end
    local env = calculate_main()
    calcs.perform = function(e, skipEHP)
      local group, new = e.player.mainSkill.minion and e.player.mainSkill.socketGroup, nil
      for i, g in ipairs(groups()) do new = new or (g == group and not tough["AllyTotalEHP" .. i]) end
      perform(e, skipEHP and not new)
      if new and e.minion then
        for i, g in ipairs(groups()) do
          if g == group then
            local out = e.minion.output
            tough["AllyTotalEHP" .. i] = out.TotalEHP
            local weakest = math.huge
            for _, hit in ipairs({ "Physical", "Fire", "Cold", "Lightning", "Chaos" }) do
              weakest = math.min(weakest, out[hit .. "MaximumHitTaken"] or math.huge)
            end
            tough["AllyWeakestTotalEHP" .. i] = weakest
          end
        end
      end
    end
    local out = env.player.output
    local dps, run = fight.measure()
    out.FightDPS = dps
    for i, ally in ipairs(run.allies) do out["AllyLife" .. i] = ally.life end
    for k, v in pairs(tough) do out[k] = v end
    out.TotalEHPManaCost = out.ManaCost
    local short = shortfall(env, before)
    if unusable(env, edits) then short.Str = 1e6 end
    for _, a in ipairs(ATTRIBUTES) do
      if short[a] > 0 then out["Req" .. a] = math.max(out["Req" .. a] or 0, out[a] or 0) + short[a] end
    end
    return env
  end)
  calcs.perform = perform
  undo()
  if not ok then error(env, 0) end
  return plain(env.player.output), plain(env.player.output.Minion)
end

function M.apply(edits)
  local undo, before = snapshot(), needs()
  local ok = perform_all(edits)
  if ok then
    local env = calculate_main()
    for _, short in pairs(shortfall(env, before)) do ok = ok and short == 0 end
    ok = ok and not unusable(env, edits)
    for _, edit in ipairs(edits) do ok = ok and not (edit[1] == "supports" and #edit[4] > MAX_SUPPORTS) end
  end
  if not ok then undo() end
  return ok
end

---- What there is to choose from ------------------------------------------------------------

local function support_info(gem)
  local effect, families = gem.grantedEffect, {}
  for i, f in ipairs(effect.gemFamily or {}) do families[i] = f end
  local stats = {}
  for _, set in ipairs(effect.statSets) do
    for _, stat in ipairs(set.constantStats or {}) do stats[#stats + 1] = stat[1] end
    for _, stat in ipairs(set.stats or {}) do stats[#stats + 1] = stat end
  end
  return { stats = table.concat(stats, " "), id = gem.id, name = gem.name, families = families, description = effect.description, lineage = effect.isLineage or false,
    colour = effect.color or 0, tier = gem.Tier or 0 }
end
-- Best level the character can use, and the attribute that stops it going higher.
local function best_level(gem, output)
  local effect, blocked = gem.grantedEffect, nil
  for level = math.min(20, gem.naturalMaxLevel), 1, -1 do
    local row = effect.levels[level]
    if row and (row.levelRequirement or 0) <= build.characterLevel then
      local short
      for _, a in ipairs(ATTRIBUTES) do
        if calcLib.getGemStatRequirement(row.levelRequirement, gem["req" .. a], false) > (output[a] or 0) then short = a end
      end
      if not short then return level, blocked end
      blocked = short
    end
  end
end

function M.describe()
  local env, out = calculate_main(), {}
  local envs = { env }
  for _, e in pairs(env.weaponSetEnvs or {}) do envs[#envs + 1] = e end
  for index, group in ipairs(groups()) do
    local gem, skill = group.gemList[1], nil
    for _, e in ipairs(envs) do
      for _, s in ipairs(e.player.activeSkillList) do
        if s.socketGroup == group and s.activeEffect.srcInstance == gem and not s.disableReason then skill = skill or s end
      end
    end
    local idle = group.source == "Default Attack" and not group.gemList[2] and not group.includeInFullDPS and index ~= build.mainSocketGroup
    if skill and not idle and group.enabled and gem.gemData and not is_support(gem) then
      local effect, current, options = gem.gemData.grantedEffect, {}, {}
      for _, g in ipairs(group.gemList) do if is_support(g) then current[#current + 1] = support_info(g.gemData) end end
      if not group.noSupports then
        for _, g in pairs(build.data.gems) do
          local e = g.grantedEffect
          if e.support and not e.legacy and not e.fromItem and not e.fromTree and not e.hidden
            and calcLib.canGrantedEffectSupportActiveSkill(e, skill) then options[#options + 1] = support_info(g) end
        end
        table.sort(options, function(a, b) return a.id < b.id end)
      end
      local level, blocked = best_level(gem.gemData, env.player.output)
      out[#out + 1] = { group = index, id = gem.skillId, gemId = gem.gemId, skill = gem.nameSpec, level = gem.level, quality = gem.quality or 0,
        corrupted = gem.corrupted or false, granted = granted(group) and true or false, main = index == build.mainSocketGroup,
        counted = group.includeInFullDPS == true, description = effect.description, bestLevel = level, blocked = blocked,
        reserves = effect.skillTypes[SkillType.HasReservation] or false, beast = gem.skillId == "SummonBeastPlayer" and gem.skillMinion or nil,
        minion = skill.minion ~= nil, costsMana = skill.activeEffect.grantedEffectLevel.cost ~= nil and (skill.activeEffect.grantedEffectLevel.cost.Mana or 0) > 0,
        current = current, options = options }
    end
  end
  local o = env.player.output
  return { groups = out, attributes = { o.Str, o.Dex, o.Int } }
end

-- Active skill gems the character could use and does not have yet.
function M.skills()
  local out, used, output = {}, {}, calculate_main().player.output
  for _, group in ipairs(groups()) do for _, gem in ipairs(group.gemList) do if gem.skillId then used[gem.skillId] = true end end end
  for id, gem in pairs(build.data.gems) do
    local e = gem.grantedEffect
    if not e.support and not used[gem.grantedEffectId] and not e.legacy and not e.fromItem and not e.fromTree and not e.hidden
      and not e.hideFromSideBar and not gem.uniqueTriggered and not (gem.reqStr + gem.reqDex + gem.reqInt == 0)
      and not e.skillTypes[SkillType.CreatesCompanion] and not (e.minionList and not e.minionList[1]) then
      local level = best_level(gem, output)
      if level then
        out[#out + 1] = { id = id, name = gem.name, level = level, description = e.description, reserves = e.skillTypes[SkillType.HasReservation] or false }
      end
    end
  end
  table.sort(out, function(a, b) return a.id < b.id end)
  return out
end

function M.beasts()
  local out = {}
  for id, m in pairs(build.data.spectres) do
    if m.monsterCategory == "Beast" and m.companionReservation and m.spawnLocation and m.spawnLocation[1] then
      out[#out + 1] = { id = id, name = m.name, reserves = m.companionReservation, where = m.spawnLocation[1] }
    end
  end
  table.sort(out, function(a, b) return a.id < b.id end)
  return out
end

return M
