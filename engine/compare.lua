-- Reads what a loaded build consists of, so builds can be put side by side.
local M = {}
local GEAR = { "Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt" }

local function lines_of(item)
  local out = {}
  for _, kind in ipairs({ "enchantModLines", "runeModLines", "implicitModLines", "explicitModLines" }) do
    for _, m in ipairs(item[kind] or {}) do out[#out + 1] = (m.line:gsub("%^x?%x+", "")) end
  end
  return out
end

-- The enemy a build is measured against, so every build can face the same one.
local function about_enemy(name) return name:find("^enemy") and not name:find("Stacks$") end
function M.enemy()
  local out = {}
  for name, v in pairs(build.configTab.input) do if about_enemy(name) then out[name] = v end end
  return out
end
function M.face(enemy)
  local input = build.configTab.input
  for name in pairs(M.enemy()) do input[name] = nil end
  for name, v in pairs(enemy) do input[name] = v end
  build.configTab:BuildModList()
end

-- Exports do not always say which skill does the damage. Keep the main skill unless another does over twice as much.
-- One that has to be charged up first (Glory, a frozen enemy...) does not count: PoB takes it as used all the time.
function M.pick_main()
  local groups, was, best, bestDps, now = build.skillsTab.socketGroupList, build.mainSocketGroup, nil, 0, 0
  for i, g in ipairs(groups) do
    if g.enabled and g.gemList[1] and (i == was or g.source ~= "Default Attack") then -- those come free with a weapon
      build.mainSocketGroup = i
      local ok, env = pcall(function()
        local env = build.calcsTab.calcs.initEnv(build, "CALCULATOR")
        build.calcsTab.calcs.perform(env)
        return env
      end)
      local out = ok and env.player.output
      local waits = out and i ~= was and env.player.mainSkill.skillTypes[SkillType.HasUsageCondition]
      local dps = out and not waits and math.max(out.CombinedDPS or 0, out.Minion and out.Minion.CombinedDPS or 0) or 0
      if i == was then now = dps end
      if dps > bestDps then best, bestDps = i, dps end
    end
  end
  build.mainSocketGroup = best and bestDps > 2 * now and best or was
  return build.mainSocketGroup ~= was
end

-- Minions that can be had several times for more Spirit: PoB counts as many as the gem's Count says, 1 after an import.
function M.minions()
  local env, out = build.calcsTab.calcs.initEnv(build, "CALCULATOR"), {}
  build.calcsTab.calcs.perform(env)
  for _, skill in ipairs(env.player.activeSkillList) do
    local spirit = skill.skillData.SpiritReservedBase
    if skill.minion and spirit and spirit > 0 and skill.skillTypes[SkillType.MultipleReservation] and skill.socketGroup and skill.socketGroup.enabled then
      local count = math.max(1, (build.calcsTab.calcs.getActiveSkillCount(skill)))
      out[#out + 1] = { name = skill.activeEffect.srcInstance.nameSpec, count = count, each = spirit / count }
    end
  end
  return out
end

function M.describe()
  local spec, tab = build.spec, build.itemsTab
  local out = { class = spec.curClassName, ascendancy = spec.curAscendClassName, level = build.characterLevel,
    nodes = {}, items = {}, jewels = {}, skills = {}, ticked = {}, minions = M.minions() }
  for id, n in pairs(spec.allocNodes) do
    if n.type == "Notable" or n.type == "Keystone" then
      out.nodes[#out.nodes + 1] = { id = id, name = n.dn, type = n.type, ascendancy = n.ascendancyName or false, lines = n.sd or {} }
    end
  end
  for _, slot in ipairs(GEAR) do
    local item = tab.items[tab.slots[slot].selItemId]
    if item then
      out.items[slot] = { raw = item:BuildRaw(), rarity = item.rarity, base = item.baseName, name = item.title or item.name, lines = lines_of(item) }
    end
  end
  for id, slot in pairs(tab.sockets) do
    local item = spec.allocNodes[id] and tab.items[slot.selItemId]
    if item then
      out.jewels[#out.jewels + 1] = { socket = id, raw = item:BuildRaw(), rarity = item.rarity, base = item.baseName, name = item.title or item.name,
        lines = lines_of(item), radius = item.jewelRadiusIndex ~= nil or item.jewelRadiusLabel ~= nil }
    elseif spec.allocNodes[id] then
      out.jewels[#out.jewels + 1] = { socket = id, name = false }
    end
  end
  for i, group in ipairs(build.skillsTab.socketGroupList) do
    local skill = group.gemList[1]
    if group.enabled and skill and skill.gemData and not skill.gemData.grantedEffect.support
      and (i == build.mainSocketGroup or group.source ~= "Default Attack") then
      local supports = {}
      for _, gem in ipairs(group.gemList) do
        if gem.enabled and gem.gemData and gem.gemData.grantedEffect.support then supports[#supports + 1] = gem.nameSpec end
      end
      out.skills[#out.skills + 1] = { group = i, name = skill.nameSpec, level = skill.level, supports = supports, main = i == build.mainSocketGroup }
    end
  end
  for name, v in pairs(build.configTab.input) do
    if v == true and name ~= "parryActive" and not name:find("^DisableEHP") then out.ticked[#out.ticked + 1] = name end
  end
  table.sort(out.ticked)
  return out
end

return M
