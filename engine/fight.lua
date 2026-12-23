-- Boss-fight damage, either sustained or an opener (one parry, then burst while the debuff lasts; everything ramps
-- up from nothing): every companion/minion plus the main skill, with combat effects taken from what the
-- build itself supplies instead of from config tick boxes.
--
-- PoB's config holds effects like "enemy is Bleeding" as fixed yes/no answers. Here each one gets an uptime worked
-- out from the hits, chances and build-up PoB reports, again for every what-if. Partial uptimes blend a calculation
-- with the effect and one without it.
local fight = {}
local band = bit.band
local calcs, config

-- Enemy effects the build's own hits can cause. vars: conditions a modifier may ask for.
local EFFECTS = {
  { name = "Bleeding", input = "conditionEnemyBleeding", vars = { "Bleeding" } },
  { name = "Poisoned", input = "conditionEnemyPoisoned", vars = { "Poisoned" } },
  { name = "Ignited", input = "conditionEnemyIgnited", vars = { "Ignited", "Burning" } },
  { name = "Chilled", input = "conditionEnemyChilled", vars = { "Chilled" } },
  { name = "Shocked", input = "conditionEnemyShocked", vars = { "Shocked" }, always = true },
  { name = "Heavy Stunned", input = "conditionEnemyHeavyStunned", vars = { "HeavyStunned", "Stunned", "Immobilised" } },
  { name = "Frozen", input = "conditionEnemyFrozen", vars = { "Frozen", "Immobilised" } },
  { name = "Electrocuted", input = "conditionEnemyElectrocuted", vars = { "Electrocuted", "Immobilised" } },
  { name = "Pinned", input = "conditionEnemyPinned", vars = { "Pinned", "Immobilised" } },
  { name = "Critically Weak", input = "conditionEnemyCriticalWeakness", vars = {}, always = true },
}
local SMALL = 0.02        -- uptime differences below this are not worth another calculation
local PARRIED_SECONDS = 2 -- base duration of the Parried debuff; PoB has no value for it
local OPENER_SECONDS = 5  -- length of the opener for builds that do not parry
local state               -- set by fight.start

-- Build-up effects. After one triggers, PoB's game data gives a raised threshold ("ThresholdModifier" %) for
-- "ModifierDuration" seconds; assumed to fall off linearly, which delays the next one.
local function buildup(kind)
  local c = data.gameConstants
  local seconds = kind == "HeavyStun" and data.monsterConstants["base_heavy_stun_duration_ms"] / 1000
    or kind == "Electrocute" and c.ElectrocuteDuration / 1000 or c[kind .. "Duration"]
  local high = 1 + c[kind .. "ThresholdModifier"] / 100
  return seconds, c[kind .. "ModifierDuration"] * (1 - math.log(high) / (high - 1))
end

local function mod_uses(mod, wanted, onEnemy)
  for _, tag in ipairs(mod) do
    if tag.type == "IgnoreCond" then return false end
    if (onEnemy and tag.type == "Condition") or (tag.type == "ActorCondition" and tag.actor == "enemy") then
      if tag.var and wanted[tag.var] then return tag.var end
      for _, v in ipairs(tag.varList or {}) do if wanted[v] then return v end end
    end
  end
end
local function irrelevant(name)
  return name:find("Immune$") or name:find("^Multiplier:") or name:find("^Condition:") or name == "ActionSpeed"
end
local function collect_uses(env, wanted, found)
  local function scan(list, onEnemy)
    for _, mod in ipairs(list) do
      if mod[1] and not irrelevant(mod.name) then
        local v = mod_uses(mod, wanted, onEnemy)
        if v then found[v] = true end
      end
    end
  end
  for _, list in pairs(env.modDB.mods) do scan(list) end
  for _, list in pairs(env.enemyDB.mods) do scan(list, true) end
  scan(env.player.mainSkill.skillModList)
  if env.minion then
    for _, list in pairs(env.minion.modDB.mods) do scan(list) end
    scan(env.minion.mainSkill.skillModList)
  end
end

local function chance(out, name)
  local crit = (out.CritChance or 0) / 100
  local hit, onCrit = out[name .. "ChanceOnHit"], out[name .. "ChanceOnCrit"]
  if hit then return (hit * (1 - crit) + onCrit * crit) / 100 end
  local best = 0
  for _, hand in ipairs({ out.MainHand, out.OffHand }) do best = math.max(best, chance(hand, name)) end
  return best
end

-- What one attacker (a companion, or the player) contributes to the enemy's state.
local function harvest(run, env, actor, skill, count)
  local out, main = actor.output, actor.mainSkill
  local dps = out.TotalDPS or 0
  local entry = { name = skill, dps = dps * count, count = count, bleed = out.BleedDPS or 0, poison = out.PoisonDPS or 0,
    ignite = out.IgniteDPS or 0, life = out.Life }
  if dps > 0 then
    local rate = (out.HitSpeed or out.Speed or 0) * (out.HitChance or 100) / 100 * (out.DpsMultiplier or 1) * count
    run.crits = (run.crits or 0) + rate * (out.CritChance or 0) / 100
    local stacks = run.stacks
    for effect, name in pairs({ Bleeding = "Bleed", Poisoned = "Poison", Ignited = "Ignite" }) do
      if (out[name .. "DPS"] or 0) > 0 then
        local n = out[name .. "StackPotential"] * out[name .. "StacksMax"] * count
        stacks[effect] = (stacks[effect] or 0) + n
        entry[effect .. "Rate"] = n / out[name .. "Duration"]
        run.seconds[effect] = out[name .. "Duration"]
      end
    end
    run.seconds.Chilled, run.seconds.Shocked = out.ChillDuration or run.seconds.Chilled, out.ShockDuration or run.seconds.Shocked
    if (out.ChillDuration or 0) > 0 then stacks.Chilled = (stacks.Chilled or 0) + rate * out.ChillDuration end
    if (out.ShockDuration or 0) > 0 then stacks.Shocked = (stacks.Shocked or 0) + rate * out.ShockDuration * chance(out, "Shock") end
    for effect, name in pairs({ ["Heavy Stunned"] = "HeavyStun", Frozen = "Freeze", Electrocuted = "Electrocute", Pinned = "Pin" }) do
      run.buildup[effect] = (run.buildup[effect] or 0) + rate * (out[name .. "BuildupAvg"] or 0)
    end
    -- Parried is a "more" multiplier on attack hits only: damage over time does not get it.
    for _, mod in ipairs(env.enemyDB.mods.DamageTaken or {}) do
      if mod.type == "MORE" and band(mod.flags or 0, ModFlag.Attack) ~= 0 and band(main.skillCfg.flags or 0, ModFlag.Attack) ~= 0 then
        for _, tag in ipairs(mod) do
          if tag.effectName == "Parry Debuff" then
            run.parry = math.max(run.parry or 0, mod.value / 100)
            entry.parried = true
          end
        end
      end
    end
    if (out.MaximumRage or 0) > 0 and rate > 0 then
      local gain = 0
      for _, mod in ipairs(actor.modDB.mods["Condition:CanGainRage"] or {}) do gain = gain + (tonumber(mod.value) or 0) end
      entry.rage, entry.maxRage, entry.rageEffect = out.Rage, out.MaximumRage, out.RageEffect or 0
      entry.ragePerSecond = gain * rate / count
      entry.rageSeconds = gain > 0 and out.MaximumRage / gain / rate * count or nil
      entry.rageHolds = (out.InherentRageLoss or 0) == 0 or count / rate < (out.InherentRageLossDelay or 0)
    end
  end
  run.allies[#run.allies + 1] = entry
end

local function set_config(assumed)
  for _, e in ipairs(EFFECTS) do config.input[e.input] = assumed[e.name] or nil end
  config:BuildModList()
end

-- One pass over every counted skill, with the enemy effects in `assumed` switched on.
local function pass(override, assumed, detail)
  set_config(assumed)
  local run = { stacks = {}, seconds = {}, buildup = {}, allies = {}, uses = {} }
  local perform, depth = calcs.perform, 0
  calcs.perform = function(env, ...)
    depth = depth + 1
    perform(env, ...)
    depth = depth - 1
    if not detail or depth > 0 then return end -- nested calls are PoB working out triggers
    local skill = env.player.mainSkill
    local count = calcs.getActiveSkillCount(skill)
    if skill.minion and env.minion then harvest(run, env, env.minion, env.minion.minionData.name, count) end
    if (env.player.output.TotalDPS or 0) > 0 then harvest(run, env, env.player, skill.activeEffect.grantedEffect.name, count) end
    collect_uses(env, state.wanted, run.uses)
    run.weak = run.weak or env.modDB:Flag(nil, "ApplyCriticalWeakness")
    run.env = run.env or env
  end
  local ok, full = pcall(calcs.calcFullDPS, build, "CALCULATOR", override or {}, {})
  calcs.perform = perform
  if not ok then error(full, 0) end
  run.dps = full.combinedDPS
  run.cull = 1 + (full.cullingDPS or 0) / math.max(full.combinedDPS - (full.cullingDPS or 0), 1e-9)
  return run
end

local function parry_seconds(env)
  local best = 0
  local envs = { env }
  for _, e in pairs(env.weaponSetEnvs or {}) do envs[#envs + 1] = e end
  for _, e in ipairs(envs) do
    for _, skill in ipairs(e.player.activeSkillList) do
      if skill.skillData.parryDebuffBaseMagnitude and skill.socketGroup and skill.socketGroup.usingSkillSet == e.weaponSet then
        best = math.max(best, (skill.skillData.parryDebuffDuration or PARRIED_SECONDS)
          * calcLib.mod(skill.skillModList, skill.skillCfg, "ParryDebuffDuration", "Duration"))
      end
    end
  end
  return best
end

-- Shocked Ground from Charged Mark, assuming the mark goes out as often as a parry and the enemy stays put.
local function ground_shock(env)
  local best = 0
  for _, skill in ipairs(env.player.activeSkillList) do
    for _, support in ipairs(skill.supportList or {}) do
      if support.grantedEffect.id == "SupportChargedMarkPlayer" then
        local trigger = data.skills["TriggeredChargedMarkPlayer"]
        for _, stat in ipairs(trigger.statSets[1].constantStats) do
          if stat[1] == "base_skill_effect_duration" then
            best = math.max(best, stat[2] / 1000 * calcLib.mod(skill.skillModList, skill.skillCfg, "Duration") / (state.parryEvery or 1))
          end
        end
      end
    end
  end
  return math.min(1, best)
end

-- Average, over the first `seconds`, of the chance that something applied `rate` times a second has started.
local function ramp(rate, seconds)
  local n = rate * seconds
  return n > 1e-9 and 1 - (1 - math.exp(-n)) / n or 0
end

local function uptimes(run)
  local up = {}
  if run.parry then
    run.parrySeconds = parry_seconds(run.env)
  end
  if not state.parryEvery then
    -- Fixed by the build as it came in: a shorter debuff must leave part of the window without it.
    state.opener = state.opener or run.parry and run.parrySeconds or OPENER_SECONDS
    run.opener = state.opener
  end
  if run.parry then
    run.parryUptime = state.parryAlways and 1 or math.min(1, run.parrySeconds / (state.parryEvery or run.opener))
  end
  for effect, n in pairs(run.stacks) do -- chance at least one is active
    up[effect] = run.opener and ramp(n / run.seconds[effect], run.opener) or 1 - math.exp(-n)
  end
  for effect, kind in pairs({ ["Heavy Stunned"] = "HeavyStun", Frozen = "Freeze", Electrocuted = "Electrocute", Pinned = "Pin" }) do
    -- build-up was calculated with Parried always on; scale it to the time it really is
    local perSecond = (run.buildup[effect] or 0) * (run.parry and (1 + run.parry * run.parryUptime) / (1 + run.parry) or 1)
    if perSecond > 0 then
      local seconds, extra = buildup(kind)
      up[effect] = run.opener and math.max(0, 1 - 100 / perSecond / run.opener) or seconds / (seconds + 100 / perSecond + extra)
    end
  end
  run.groundShock = ground_shock(run.env) * (run.opener and ramp(run.crits or 0, run.opener) or 1) -- a crit sets it off
  up.Shocked = 1 - (1 - (up.Shocked or 0)) * (1 - run.groundShock)
  up["Critically Weak"] = run.weak and 1 or 0
  for name in pairs(state.pinned) do up[name] = 1 end
  return up
end

-- Damage per second over a long fight. Returns dps and, for the report, the run and uptimes behind it.
function fight.measure(override)
  local run = pass(override, state.assumed, true)
  local up = uptimes(run)
  local dps = run.dps
  if run.parry then
    local hits = 0
    for _, a in ipairs(run.allies) do if a.parried then hits = hits + a.dps * run.cull end end
    run.parryHits = hits / (1 + run.parry)                                     -- attack hits without the debuff
    dps = dps - hits + run.parryHits * (1 + run.parry * run.parryUptime)
  end
  if run.opener then
    -- Rage builds hit by hit, and damage over time only counts once it has been applied.
    local lost = 0
    for _, a in ipairs(run.allies) do
      if (a.rageEffect or 0) > 0 then
        local full = a.ragePerSecond > 0 and a.maxRage / a.ragePerSecond or math.huge
        local t = run.opener
        a.averageRage = a.maxRage * (t <= full and t / full / 2 or 1 - full / t / 2)
        lost = lost + a.dps * (1 - (1 + a.averageRage / a.maxRage * a.rageEffect / 100) / (1 + a.rageEffect / 100))
      end
    end
    for effect, name in pairs({ Bleeding = "bleed", Poisoned = "poison", Ignited = "ignite" }) do
      local best, rate = 0, 0
      for _, a in ipairs(run.allies) do if a[name] > best then best, rate = a[name], a[effect .. "Rate"] or 0 end end
      if best > 0 then
        local steady = math.min(1, rate * run.seconds[effect])
        lost = lost + best * math.max(0, 1 - ramp(rate, run.opener) / steady)
      end
    end
    dps = dps - lost * run.cull
  end
  local base = run.dps
  for _, e in ipairs(EFFECTS) do
    local want, have = up[e.name] or 0, state.assumed[e.name] and 1 or 0
    local used = e.always
    for _, v in ipairs(e.vars) do used = used or run.uses[v] end
    if used and math.abs(want - have) > SMALL then
      local other = {}
      for k, v in pairs(state.assumed) do other[k] = v end
      other[e.name] = have == 0 or nil
      local flipped = pass(override, other)
      dps = dps * (1 + math.abs(want - have) * (flipped.dps / base - 1))
    end
  end
  set_config(state.assumed)
  run.up = up
  return dps, run
end

-- Choose which skills count and which effects are normally on. options: parryEvery = seconds between parries,
-- nil for the opener.
function fight.start(options)
  calcs, config = build.calcsTab.calcs, build.configTab
  state = { parryEvery = options.parryEvery, pinned = {}, assumed = {}, wanted = {}, ticked = {} }
  for _, e in ipairs(EFFECTS) do
    for _, v in ipairs(e.vars) do state.wanted[v] = true end
    if config.input[e.input] then state.ticked[e.name] = true; state.assumed[e.name] = true end
  end
  state.parryAlways = config.input.parryActive or false
  config.input.parryActive = true
  if (config.input.multiplierMinionRage or 0) == 0 then config.input.multiplierMinionRage = 1000 end
  config:BuildModList()

  local groups, main, chosen = build.skillsTab.socketGroupList, build.mainSocketGroup, false
  for _, g in ipairs(groups) do chosen = chosen or g.includeInFullDPS end
  local env = calcs.initEnv(build, "CALCULATOR")
  if not chosen then
    for _, skill in ipairs(env.player.activeSkillList) do
      if skill.minion and skill.socketGroup and skill.socketGroup.enabled then skill.socketGroup.includeInFullDPS = true end
    end
  end
  groups[main].includeInFullDPS = true
  -- The player's own Rage only when the player is the one attacking.
  if not env.player.mainSkill.minion and (config.input.multiplierRage or 0) == 0 then config.input.multiplierRage = 1000 end

  -- Settle which effects are usually on: they depend on each other a little (crits, attack speed).
  for _ = 1, 3 do
    local run = pass(nil, state.assumed, true)
    local up = uptimes(run)
    if not state.damaging then
      state.damaging = true
      for _, e in ipairs(EFFECTS) do -- ticked by the player, but nothing here explains it: trust the player
        if state.ticked[e.name] and (up[e.name] or 0) < SMALL and e.name ~= "Critically Weak" then state.pinned[e.name] = true end
      end
      -- Skip minions that never deal damage (healers), so what-ifs stay quick.
      if not chosen then
        for _, skill in ipairs(run.env.player.activeSkillList) do
          local g = skill.socketGroup
          if g and g.includeInFullDPS and g ~= groups[main] then
            local any = false
            for _, a in ipairs(run.allies) do any = any or (skill.minion and a.name == skill.minion.minionData.name and a.dps > 0) end
            g.includeInFullDPS = any
          end
        end
      end
    end
    local settled = {}
    for _, e in ipairs(EFFECTS) do if state.pinned[e.name] or (up[e.name] or 0) >= 0.5 then settled[e.name] = true end end
    state.assumed = settled
  end
  set_config(state.assumed)
end

function fight.on() return state ~= nil end

---- Report ----------------------------------------------------------------------------------

function fight.details()
  local dps, run = fight.measure()
  local effects = {}
  for _, e in ipairs(EFFECTS) do
    effects[#effects + 1] = { name = e.name, uptime = run.up[e.name] or 0, pinned = state.pinned[e.name] or false, ticked = state.ticked[e.name] or false }
  end
  return { dps = dps, allies = run.allies, effects = effects, groundShock = run.groundShock, opener = run.opener, parry = run.parry and { more = run.parry, seconds = run.parrySeconds,
    uptime = run.parryUptime, always = state.parryAlways, every = state.parryEvery } or nil }
end

-- Effects the build mentions but whose uptime PoB gives no way to work out: what each would add if it were on.
local UNCOUNTED = {
  { input = "conditionEnemyIntimidated", label = "Enemy Intimidated", text = "intimidate" },
  { input = "conditionEnemyArmourBroken", label = "Enemy Armour fully Broken", text = "break armour" },
  { input = "minionBuffOnslaught", label = "Minions have Onslaught", text = "onslaught" },
  { input = "buffOnslaught", label = "You have Onslaught", text = "onslaught" },
  { input = "minionbuffUnholyMight", label = "Minions have Unholy Might", text = "unholy might" },
  { input = "conditionEnemyMaimed", label = "Enemy Maimed", text = "maim" },
  { input = "conditionEnemyBlinded", label = "Enemy Blinded", text = "blind" },
}
local function sources(pattern)
  local found, seen = {}, {}
  local function check(name, line)
    if line and line:lower():find(pattern, 1, true) and not seen[name] then seen[name] = true; found[#found + 1] = name end
  end
  local set = calcs.initEnv(build, "CALCULATOR").weaponSet
  for _, node in pairs(build.spec.allocNodes) do
    if (node.allocMode or 0) == 0 or node.allocMode == set then for _, l in ipairs(node.sd or {}) do check(node.dn, l) end end
  end
  for slot, s in pairs(build.itemsTab.slots) do
    local item = not slot:find("Swap") and build.itemsTab.items[s.selItemId]
    if item then
      for _, kind in ipairs({ "enchantModLines", "runeModLines", "implicitModLines", "explicitModLines" }) do
        for _, m in ipairs(item[kind] or {}) do check(item.name, m.line) end
      end
    end
  end
  for _, g in ipairs(build.skillsTab.socketGroupList) do
    for _, gem in ipairs(g.enabled and g.gemList or {}) do
      if gem.gemData and gem.enabled then check(gem.nameSpec, gem.gemData.grantedEffect.description) end
    end
  end
  return found
end
function fight.uncounted()
  local base, out = fight.measure(), {}
  for _, u in ipairs(UNCOUNTED) do
    local from = not config.input[u.input] and sources(u.text) or {}
    if #from > 0 then
      config.input[u.input] = true
      local with = fight.measure()
      config.input[u.input] = nil
      set_config(state.assumed)
      if with > base * 1.005 then out[#out + 1] = { label = u.label, gain = with / base - 1, from = from } end
    end
  end
  return out
end

return fight
