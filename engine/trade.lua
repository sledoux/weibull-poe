-- What trade_links.py needs from PoB to search for one exact item. Reads only.
local trade = {}

function trade.stats()
  local out = {}
  for _, group in ipairs(LoadModule("Data/TradeSiteStats")) do
    for _, entry in ipairs(group.entries) do
      if entry.id:find("^explicit%.") then out[#out + 1] = { id = entry.id, text = entry.text } end
    end
  end
  return out
end

-- Uniques that drop in several versions today, with the lines that differ between them.
function trade.versions()
  local out = {}
  for kind, list in pairs(data.uniques) do
    if kind ~= "race" and kind ~= "new" then
      for _, raw in ipairs(list) do
        local item = new("Item"):Item(raw, "UNIQUE")
        local now, count = {}, 0
        for i, name in ipairs(item.variantList or {}) do
          if name ~= "Current" and not name:find("Pre %d") and not name:find("^%d") then now[i], count = true, count + 1 end
        end
        if item.title and count > 1 then
          local lines = {}
          for _, m in ipairs(item.explicitModLines) do
            for v in pairs(m.variantList or {}) do
              if now[v] then lines[#lines + 1] = m.line; break end
            end
          end
          out[item.title] = lines
        end
      end
    end
  end
  return out
end

-- An item's own modifiers, without quality.
function trade.read(raw)
  local item, lines = new("Item"):Item(raw), {}
  for i, m in ipairs(item.explicitModLines) do lines[i] = itemLib.applyRange(m.line, m.range or 0.5, 1) end
  local passives = {}
  -- Only Megalomaniac's passives make it what it is; on an amulet they are an anoint, which anyone can change.
  local own = item.title == "Megalomaniac"
  for _, l in ipairs(own and #item.enchantModLines > 0 and item.enchantModLines or own and item.explicitModLines or {}) do
    local node = build.spec.tree.notableMap[(l.line:match("^Allocates (.+)$") or ""):lower()]
    if node then passives[#passives + 1] = tostring(node.id) end
  end
  return { name = item.title or item.name, passives = passives, base = item.baseName, unique = item.rarity == "UNIQUE", lines = lines }
end

return trade
