"""Finds the cheapest way to craft an item: which currency to use in every state the item can be in.

The item is reduced to what matters: which wanted modifiers it has (good enough, or too low a tier) and how many
useless ones sit on each side. Every orb, omen, essence, bone, fracture and reforge is a gamble between such states, so
the cheapest plan is a shortest path problem with known odds: solved exactly, for the odds assumed in crafting.py.
Failed items are either repaired or replaced by a new base, whichever is cheaper, and that is part of the cost.

Simplified: useless modifiers are alike (each takes an average share of the pool), and with four or more wanted
modifiers (or Whittling) a too low tier counts as any useless one, which can shift the cost by up to about a tenth. Not considered, because
their odds are unknown or nothing has a price: Homogenising and Catalysing omens, Altered Collarbones, fluxes, Vaal Orbs,
sanctifying. Omen of Whittling only when asked for; of several low-level modifiers any is taken to be the lowest.
"""
import random
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import lupa.luajit21 as lupa

from .crafting import FLOORS, REVEALED, TIERS, Item, family_weights, legal, reveal_miss

SIDES = ("Prefix", "Suffix")
SIDE_OMEN = {"Prefix": "Sinistral", "Suffix": "Dextral"}
PLAIN, FRACTURED, CRAFTED, DESECRATED = range(4)
FLAG = ("", " (fractured)", " (crafted)", " (desecrated)")
LOW, JUNK = 100, 200     # codes: i = wanted modifier i, LOW + i = its family at too low a tier, JUNK + side = useless,
WEAK = 2                 # JUNK + WEAK + side = useless and of a lower level than anything wanted: what Whittling removes
SWAPS = ("Perfect Essence", "Essence of Hysteria", "Essence of Delirium", "Essence of Horror", "Essence of Insanity", "Essence of the Abyss")
BONES = {"weapon": "Jawbone", "Quiver": "Jawbone", "armour": "Rib", "Amulet": "Collarbone", "Ring": "Collarbone",
         "Belt": "Collarbone", "Jewel": "Cranium"}
MARKS = {"weapon": ("Crimson Iron", "Sanguine Iron", "Sovereign Iron"), "armour": ("Scarlet Hide", "Incurable Hide", "Undying Hide"),
         "jewellery": ("Vermilion Gold", "Auric Gold", "Eternal Gold"), "Jewel": (None, "Raw Bloodstone", None)}
MARKS |= {"Quiver": MARKS["weapon"], "Belt": MARKS["armour"], "Ring": MARKS["jewellery"], "Amulet": MARKS["jewellery"]}
AGAIN = "Give up and buy the base again"
VIALS = {"conquerors_karui_mod": "Bloodvial of Komaki", "conquerors_ezomyte_mod": "Bloodvial of Eldra",
         "conquerors_maraketh_mod": "Bloodvial of Rithva", "conquerors_vampire_mod": "Bloodvial of Sevira"}
LORDS = {"ulaman_mod": "Omen of the Sovereign", "amanamu_mod": "Omen of the Liege", "kurgal_mod": "Omen of the Blackblooded"}
CASTER = ("Sceptre", "Wand", "Staff")  # weapons without damage of their own
PLAIN_BASE = 2.0         # Exalted Orbs allowed for a plain base; no source of prices
MOST_STATES = 60000

SOLVE = r"""
-- s: first action of each state; a: first outcome of each action; cost; to, p: outcomes. Goal states have no actions.
-- r: the state most failures return to. Policy iteration: the cost of a policy is worked out as A + B * v[r], where A is
-- the cost until the goal or r and B the chance to end up in r, because going round through r is what converges slowly.
return function(ns, s, a, cost, to, p, r, rounds)
  local v, best, A, B = {}, {}, {}, {}
  for i = 1, ns do v[i], A[i], B[i] = 0, 0, 0 end
  local function try(i, k)
    local sum, stay = cost[k], 0
    for o = a[k], a[k + 1] - 1 do
      if to[o] == i then stay = stay + p[o] else sum = sum + p[o] * v[to[o]] end
    end
    return stay < 1 - 1e-12 and sum / (1 - stay) or math.huge
  end
  local function improve(margin)
    local changed = 0
    for i = 1, ns do
      if s[i + 1] > s[i] then
        local least = best[i] and try(i, best[i]) * (1 - margin) or math.huge
        for k = s[i], s[i + 1] - 1 do
          local x = try(i, k)
          if x < least then least = x; if best[i] ~= k then best[i] = k; changed = changed + 1 end end
        end
        if margin == 0 then v[i] = least end
      end
    end
    return changed
  end
  for _ = 1, 60 do improve(0) end
  local settled = false
  for round = 1, rounds do
    for sweep = 1, 20000 do
      local moved = 0
      for i = ns, 1, -1 do
        local k = best[i]
        if k then
          local sum, back, stay = cost[k], 0, 0
          for o = a[k], a[k + 1] - 1 do
            local t = to[o]
            if t == r then back = back + p[o]
            elseif t == i then stay = stay + p[o]
            else sum = sum + p[o] * A[t]; back = back + p[o] * B[t] end
          end
          sum, back = sum / (1 - stay), back / (1 - stay)
          moved = math.max(moved, math.abs(sum - A[i]) / (1 + sum), math.abs(back - B[i]))
          A[i], B[i] = sum, back
        end
      end
      if moved < 1e-11 then break end
    end
    if B[r] < 1 - 1e-10 then
      local x = A[r] / (1 - B[r])
      for i = 1, ns do if best[i] then v[i] = A[i] + B[i] * x end end
      v[r] = x
      if improve(1e-9) == 0 then settled = true; break end
    else
      for _ = 1, 500 do improve(0) end
    end
  end
  for i = 1, ns do best[i] = best[i] or 0 end
  return v, best, settled
end
"""


@dataclass(frozen=True)
class Want:
    """A wanted modifier: any of `mods` (the good enough tiers of one family)."""
    mods: tuple
    must: bool = True

    @property
    def side(self): return self.mods[0].side
    @property
    def group(self): return self.mods[0].group
    @property
    def lowest(self): return min(self.mods, key=lambda m: m.level)
    @property
    def name(self): return " / ".join(self.lowest.lines)


@dataclass
class Plan:
    cost: float              # expected Exalted Orbs from the start, without the first base
    values: dict = field(repr=False)     # {state: expected cost from there}
    policy: dict = field(repr=False)     # {state: (action name, {material: count}, {state: chance})}
    start: tuple = ()


class TooLarge(ValueError):
    pass


class Planner:
    def __init__(self, base, wants, need=None, market=None, model="equal", base_price=PLAIN_BASE, weights=None, only=None, whittle=False):
        """base: a craft_data.Worn of the plain base. need: how many of `wants` are enough (all by default).
        weights: {Mod: weight} as weights.weights gives; it replaces `model`.
        only: names of the materials that may be used ("base" for new plain bases); everything by default.
        whittle: also consider Omen of Whittling, which needs the level of useless modifiers and so many more states."""
        self.base, self.wants, self.market, self.model, self.base_price = base, list(wants), market, model, base_price
        self.listed, self.only, self.merge = weights, only, len(self.wants) >= 4 or whittle
        self.blood = base.mods.get("Bloodmarked", [])
        self.weakest = min(m.level for w in self.wants for m in w.mods)
        self.split = whittle and self.weakest > 1 and self.may("Omen of Whittling")
        self.need = len(self.wants) if need is None else need
        self.level, self.info = base.item.level, base.info
        self.limit = 2 if base.item.jewel else 3
        self.pool, self.cursed = base.mods["Item"], base.mods["Item"] + base.mods["Desecrated"]
        self.by_group = {(w.side, w.group): i for i, w in enumerate(self.wants)}
        self.good = {m: i for i, w in enumerate(self.wants) for m in w.mods}
        for side in SIDES:
            if sum(w.side == side and w.must for w in self.wants) > self.limit: raise ValueError(f"more than {self.limit} {side.lower()}es wanted")
        self.shares, self.adds, self.reveals, self.missing = {}, {}, {}, set()

    def may(self, *names):
        return all(self.market.price(n) is not None and (not self.only or n in self.only) for n in names)

    def code(self, mod):
        """What a modifier means for this goal."""
        if mod in self.good: return self.good[mod]
        i = self.by_group.get((mod.side, mod.group))
        if i is not None and not self.merge: return LOW + i
        return JUNK + SIDES.index(mod.side) + (WEAK if self.split and mod.level < self.weakest else 0)

    # -- states: (rarity, ((code, flag), ...)) --

    def state(self, rarity="NORMAL", have=(), junk=(0, 0)):
        """have: [(index of a want, flag)]; junk: useless prefixes and suffixes."""
        return rarity, tuple(sorted(list(have) + [(JUNK, PLAIN)] * junk[0] + [(JUNK + 1, PLAIN)] * junk[1]))

    def side(self, code):
        return (code - JUNK) % 2 if code >= JUNK else SIDES.index(self.wants[code % LOW].side)

    def room(self, state):
        most = {"NORMAL": 0, "MAGIC": 1, "RARE": self.limit, "CORRUPTED": 0}[state[0]]
        full = Counter(self.side(c) for c, _ in state[1])
        return [i for i in (0, 1) if full[i] < most]

    def done(self, state):
        have = {c for c, _ in state[1] if c < LOW}
        return state[0] in ("RARE", "CORRUPTED") and len(have) >= self.need and all(i in have for i, w in enumerate(self.wants) if w.must)

    # -- odds --

    def share(self, floor, cursed=False):
        """What can appear, by meaning: ({code: weight}, [families of useless ones per side], [their weight per side])."""
        key = floor, cursed
        if key not in self.shares:
            mods = self.cursed if cursed else self.pool
            weight = self.listed or family_weights([m for m in mods if m.level <= self.level], self.model)
            codes, families, total = Counter(), [set(), set()], Counter()
            for m in legal(mods, self.level, floor):
                c = self.code(m)
                if c < JUNK: codes[c] += weight[m]
                else: families[self.side(c)].add(m.group); total[c] += weight[m]
            self.shares[key] = codes, [len(f) for f in families], total
        return self.shares[key]

    def weights(self, state, side, floor):
        codes, families, total = self.share(floor)
        taken = {c % LOW for c, _ in state[1] if c < JUNK}
        out = {}
        for s in self.room(state) if side is None else [side] if side in self.room(state) else []:
            for c, w in codes.items():
                if self.side(c) == s and c % LOW not in taken: out[c] = w
            junk = sum(c >= JUNK and self.side(c) == s for c, _ in state[1])
            for c, w in total.items():
                if self.side(c) == s and families[s] > junk: out[c] = w * (1 - junk / families[s])
        return out

    def add(self, state, side=None, floor=0, flag=PLAIN):
        """{state: chance} after one random modifier, or None if none fits."""
        key = state, side, floor, flag
        if key not in self.adds:
            w = self.weights(state, side, floor)
            total = sum(w.values())
            self.adds[key] = {(state[0], tuple(sorted(state[1] + ((c, flag),)))): x / total for c, x in w.items()} if total else None
        return self.adds[key]

    def then(self, outcomes, step):
        """Applies `step` to every outcome."""
        out = Counter()
        for s, p in (outcomes or {}).items():
            after = step(s)
            if not after: return None
            for t, q in after.items(): out[t] += p * q
        return dict(out) or None

    def remove(self, state, side=None, fits=None):
        """One random modifier goes; fits: only those that leave room for a modifier on that side."""
        pool = [a for a in state[1] if a[1] != FRACTURED and side in (None, self.side(a[0]))]
        if fits is not None: pool = [a for a in pool if fits in self.room(self.without(state, a))]
        out = Counter()
        for a in pool: out[self.without(state, a)] += 1 / len(pool)
        return dict(out) or None

    @staticmethod
    def without(state, affix):
        rest = list(state[1]); rest.remove(affix)
        return state[0], tuple(rest)

    def reveal(self, state, side, floor, echoes, lord=None):
        """Best of three modifiers: the hardest wanted one to get; otherwise a useless one.
        lord: tag of the Abyss lord one of the three is certain to come from."""
        here = [s for s in self.room(state) if side in (None, s)]
        ordinary = {s: self.weights(state, s, floor) for s in here}
        total, out = sum(sum(w.values()) for w in ordinary.values()), Counter()
        for s in here:
            share = sum(ordinary[s].values()) / total if total else 1 / len(here)
            for c, p in self.reveal_on(state, s, ordinary[s], floor, echoes, lord).items(): out[c] += share * p
        return {(state[0], tuple(sorted(state[1] + ((c, DESECRATED),)))): p for c, p in out.items() if p > 0}

    def reveal_on(self, state, side, rest, floor, echoes, lord):
        """{code: chance} for a reveal on one side; rest: weights of the ordinary modifiers there."""
        taken = tuple(sorted({c % LOW for c, _ in state[1] if c < JUNK}))
        key = side, tuple(sorted(rest.items())), taken, floor, echoes, lord
        if key in self.reveals: return self.reveals[key]
        pool, name, total = {}, SIDES[side], sum(rest.values()) or 1.0
        for c, w in rest.items():            # useless ones as so many equal families
            if c < JUNK: pool[_Option(c, name, c % LOW)] = w / total
            else:
                n = max(1, self.share(floor)[1][side])
                for k in range(n): pool[_Option(c, name, ("junk", c, k))] = w / n / total
        only, sure = [], []
        for m in legal(self.base.mods["Desecrated"], self.level, floor):
            c = self.code(m)
            if m.side != name or (c < JUNK and c % LOW in taken): continue
            only.append(_Option(c, name, ("only", m.id)))
            if lord and lord in m.tags: sure.append(only[-1])
        chance = {c: 1 - reveal_miss(pool, only, {o for o in [*pool, *only] if o.code == c}, REVEALED, sure)
                  for c in {o.code for o in [*pool, *only] if o.code < LOW}}
        out, before, hit = {}, 0.0, set()
        for c in sorted(chance, key=chance.get):
            hit |= {o for o in [*pool, *only] if o.code == c}
            now = 1 - reveal_miss(pool, only, hit, REVEALED, sure)
            out[c], before = now - before, now
        if echoes: out, before = {c: p * (2 - before) for c, p in out.items()}, before * (2 - before)
        junk = {c: w for c, w in rest.items() if c >= LOW}
        for c, w in (junk or {JUNK + side: 1.0}).items(): out[c] = (1 - before) * w / (sum(junk.values()) or 1.0)
        self.reveals[key] = out
        return out

    # -- what can be done --

    def kind(self, table):
        t = self.info["type"]
        if t in table: return table[t]
        if self.info["weapon"] or t in CASTER: return table["weapon"]
        return table["armour"] if self.info["armour"] else None

    def moves(self, state):
        """[(name, {material: count}, {state: chance})]"""
        out, rarity, affixes = [], state[0], state[1]
        def move(name, uses, outcomes):
            if outcomes: out.append((name, uses, outcomes))
        def tiers(kind, orb, step):
            for t, prefix in enumerate(TIERS):
                if t and FLOORS[kind][t] > self.level: continue
                step(f"{prefix}{orb}", FLOORS[kind][t])
        flags = {f for _, f in affixes}
        as_rare = ("RARE", affixes)
        if rarity == "NORMAL":
            tiers("transmute", "Orb of Transmutation", lambda n, f: move(n, {n: 1}, self.add(("MAGIC", ()), None, f)))
            four = {("RARE", ()): 1.0}
            for _ in range(4): four = self.then(four, self.add)
            move("Orb of Alchemy", {"Orb of Alchemy": 1}, four)
        if rarity == "MAGIC":
            tiers("augment", "Orb of Augmentation", lambda n, f: move(n, {n: 1}, self.add(state, None, f)))
            tiers("regal", "Regal Orb", lambda n, f: move(n, {n: 1}, self.add(as_rare, None, f)))
        for name, mod in self.sure(rarity):
            i = self.good[mod]
            if any(c in (i, LOW + i) for c, _ in affixes) and rarity == "MAGIC" or CRAFTED in flags: continue
            put = lambda s: {(s[0], tuple(sorted(s[1] + ((i, CRAFTED),)))): 1.0} if not any(c in (i, LOW + i) for c, _ in s[1]) else None
            if rarity == "MAGIC": move(name, {name: 1}, put(as_rare))
            else:
                here = SIDES.index(mod.side)
                move(name, {name: 1}, self.then(self.remove(state, None, here), put))
                for s in (0, 1):
                    omen = f"Omen of {SIDE_OMEN[SIDES[s]]} Crystallisation"
                    move(f"{name} + {omen}", {name: 1, omen: 1}, self.then(self.remove(state, s, here), put))
        if affixes and rarity != "NORMAL":
            orb = "Orb of Annulment"
            move(orb, {orb: 1}, self.remove(state))
            if rarity == "RARE":
                for s in (0, 1):
                    omen = f"Omen of {SIDE_OMEN[SIDES[s]]} Annulment"
                    move(f"{orb} + {omen}", {orb: 1, omen: 1}, self.remove(state, s))
                if DESECRATED in flags:
                    a = next(a for a in affixes if a[1] == DESECRATED)
                    move(f"{orb} + Omen of Light", {orb: 1, "Omen of Light": 1}, {self.without(state, a): 1.0})
        if rarity != "RARE": return out
        def exalt(name, floor):
            move(name, {name: 1}, self.add(state, None, floor))
            for s in (0, 1):
                omen = f"Omen of {SIDE_OMEN[SIDES[s]]} Exaltation"
                move(f"{name} + {omen}", {name: 1, omen: 1}, self.add(state, s, floor))
            omen = "Omen of Greater Exaltation"
            move(f"{name} + {omen}", {name: 1, omen: 1}, self.then(self.add(state, None, floor), lambda s: self.add(s, None, floor)))
        def chaos(name, floor):
            step = lambda s: self.add(s, None, floor)
            move(name, {name: 1}, self.then(self.remove(state), step))
            for s in (0, 1):
                omen = f"Omen of {SIDE_OMEN[SIDES[s]]} Erasure"
                move(f"{name} + {omen}", {name: 1, omen: 1}, self.then(self.remove(state, s), step))
            if self.split:
                weak = [a for a in affixes if a[1] != FRACTURED and a[0] >= JUNK + WEAK]
                out_ = Counter()
                for a in weak: out_[self.without(state, a)] += 1 / len(weak)
                move(f"{name} + Omen of Whittling", {name: 1, "Omen of Whittling": 1}, self.then(dict(out_), step))
        tiers("exalt", "Exalted Orb", exalt)
        tiers("chaos", "Chaos Orb", chaos)
        bone = self.kind(BONES)
        if bone and DESECRATED not in flags:
            for t, prefix in enumerate(("Gnawed", "Preserved", "Ancient")):
                if t == 0 and self.level > 64: continue
                name = f"{prefix} {bone}"
                for s in (None, 0, 1):
                    omen = {} if s is None else {f"Omen of {SIDE_OMEN[SIDES[s]]} Necromancy": 1}
                    opened = {state: 1.0} if (s in self.room(state) if s is not None else self.room(state)) else self.remove(state, s)
                    for echo in ({}, {"Omen of Abyssal Echoes": 1}):
                        for tag in [None, *self.lords()]:
                            lord = {LORDS[tag]: 1} if tag else {}
                            move(" + ".join([name, *omen, *lord, *echo]), {name: 1} | omen | lord | echo,
                                 self.then(opened, lambda x: self.reveal(x, s, FLOORS["bone"][t], bool(echo), tag)))
                omen = "Omen of Putrefaction"     # everything but a fractured modifier becomes a choice of three
                odds = {(state[0], tuple(a for a in affixes if a[1] == FRACTURED)): 1.0}
                for s in (0, 1):
                    for _ in range(self.limit - sum(self.side(c) == s for c, f in affixes if f == FRACTURED)):
                        odds = self.then(odds, lambda x: self.reveal(x, s, FLOORS["bone"][t], False))
                ends = Counter()                   # corrupted: finished or worthless
                for x, q in (odds or {}).items(): ends[("CORRUPTED", x[1] if self.done(x) else ())] += q
                move(f"{name} + {omen}", {name: 1, omen: 1}, dict(ends))
        if FRACTURED not in flags:
            pool = [a for a in affixes if a[1] != DESECRATED]
            if len(pool) >= 4:
                odds = Counter()
                for a in pool:
                    s = self.without(state, a)
                    odds[s[0], tuple(sorted(s[1] + ((a[0], FRACTURED),)))] += 1 / len(pool)
                move("Fracturing Orb", {"Fracturing Orb": 1}, dict(odds))
            marks, junk = self.kind(MARKS), [a for a in affixes if a[0] >= LOW and a[1] != DESECRATED]
            suffix = next((a for a in junk if self.side(a[0]) == 1), None)
            for tag, vial in VIALS.items():       # one Bloodmark, reforged together with any Forgemarks
                pool = [m for m in self.blood if tag in m.tags and m.level <= self.level]
                if not suffix or not any(m in self.good for m in pool): continue
                rest = list(junk); rest.remove(suffix)
                for t, name in enumerate([None, *(marks or ())]):
                    if t and (not name or not rest or (t == 1 and self.level > 64)): continue
                    after = state
                    for a in [suffix] + (rest if t else []): after = self.without(after, a)
                    odds = Counter()
                    for m in pool:
                        c = self.code(m)
                        if c < LOW and any(x == c for x, _ in after[1]): c = JUNK + 1
                        odds[after[0], tuple(sorted(after[1] + ((c, FRACTURED),)))] += 1 / len(pool)
                    odds = dict(odds)
                    for a in rest if t else []:
                        odds = self.then(odds, lambda s: self.add(s, self.side(a[0]), FLOORS["forgemark"][t - 1], FRACTURED))
                    move(f"{vial} on a useless suffix" + (f" and {name} on the other useless modifiers" if t else "") + ", then reforge",
                         {vial: 1} | ({name: len(rest)} if t else {}), odds)
            for t, name in enumerate(marks or ()):
                if not name or not junk or (t == 0 and self.level > 64): continue
                for marked in {tuple(junk), *(tuple(a for a in junk if self.side(a[0]) == s) for s in (0, 1))} - {()}:
                    after = state
                    for a in marked: after = self.without(after, a)
                    odds = {after: 1.0}
                    for a in marked:
                        odds = self.then(odds, lambda s: self.add(s, self.side(a[0]), FLOORS["forgemark"][t], FRACTURED))
                    where = "" if len(marked) == len(junk) else f" {SIDES[self.side(marked[0][0])].lower()}"
                    move(f"{name} on every useless{where} modifier, then reforge", {name: len(marked)}, odds)
        return out

    def lords(self):
        """Abyss lords with a wanted modifier, where their omens work: weapons and jewellery, which leaves out belts."""
        if not self.info["weapon"] and self.info["type"] not in (*CASTER, "Ring", "Amulet"): return []
        return [t for t in LORDS if any(t in m.tags for m in self.good)]

    def almost(self, i, full):
        """The Rare with every wanted modifier but i, useless ones elsewhere, and one place free unless full. None if impossible."""
        mine, have = self.side(i), [(k, PLAIN) for k in range(len(self.wants)) if k != i]
        junk = [self.limit - sum(self.side(c) == s for c, _ in have) - (s == mine and not full) for s in (0, 1)]
        return self.state("RARE", have, junk) if min(junk) >= 0 else None

    def slot(self, i, full, worth=0.0):
        """All ways to get wanted modifier i when everything else is there: (cost, chance to get it, chance to lose
        something wanted, method, cost per hit if every miss wastes an item of this worth), best first."""
        state, have, out = self.almost(i, full), [(k, PLAIN) for k in range(len(self.wants)) if k != i], []
        for name, uses, outcomes in self.moves(state) if state else []:
            cost = self.price(uses)
            codes = [({c for c, _ in s[1]}, p) for s, p in outcomes.items()]
            hit = sum(p for c, p in codes if i in c and all(k in c for k, _ in have))
            if cost is not None and hit > 0: out.append((cost, hit, sum(p for c, p in codes if any(k not in c for k, _ in have)), name,
                                                    (cost + worth * (1 - hit)) / hit))
        return sorted(out, key=lambda x: x[4])

    def sure(self, rarity):
        """Essences and emotions that give a wanted modifier: (name, Mod)."""
        for name, mod in self.base.essences + self.base.emotions:
            swap = name.startswith(SWAPS) or (name, mod) in self.base.emotions
            if mod in self.good and swap == (rarity == "RARE") and rarity != "NORMAL": yield name, mod

    def price(self, uses):
        total = 0.0
        for name, n in uses.items():
            each = self.market.price(name)
            if each is None: self.missing.add(name); return None
            total += each * n
        return total

    # -- solving --

    def solve(self, starts=(), again=None):
        """A Plan from a plain base; its values also cover `starts`. again: (state, price) of a better base that can be
        bought any number of times, besides the plain one."""
        plain = self.state()
        index, order, actions = {plain: 0}, [plain], []
        for s in [*starts, *([again[0]] if again else [])]:
            if s not in index: index[s] = len(order); order.append(s)
        n = 0
        while n < len(order):
            s, mine = order[n], []
            if not self.done(s):
                for name, uses, outcomes in self.moves(s):
                    if self.only and not set(uses) <= set(self.only): continue
                    cost = self.price(uses)
                    if cost is None or outcomes == {s: 1.0}: continue
                    mine.append((name, uses, outcomes, cost))
                mine = self.sensible(mine)
                if s != plain and (not self.only or "base" in self.only): mine.append(("Start over with a new base", {"base": 1}, {plain: 1.0}, self.base_price))
                if again and s != again[0]: mine.append((AGAIN, {"bought base": 1}, {again[0]: 1.0}, again[1]))
                for _, _, outcomes, _ in mine:
                    for t in outcomes:
                        if t not in index: index[t] = len(order); order.append(t)
                if len(order) > MOST_STATES: raise TooLarge("too many possibilities; ask for fewer modifiers at once")
            actions.append(mine); n += 1
        self.possible(order, index, actions)
        firsts, outs, cost, to, p, flat = [1], [1], [], [], [], []
        for mine in actions:
            for act in mine:
                for t, q in act[2].items(): to.append(index[t] + 1); p.append(q)
                outs.append(len(to) + 1); cost.append(act[3]); flat.append(act)
            firsts.append(len(cost) + 1)
        lua = lupa.LuaRuntime()
        table = lua.table_from
        v, best, self.converged = lua.execute(SOLVE)(len(order), table(firsts), table(outs), table(cost), table(to), table(p),
                                                         index[again[0] if again else plain] + 1, 60)
        values, policy = {}, {}
        for i, s in enumerate(order):
            if not actions[i] and not self.done(s): continue
            values[s] = v[i + 1]
            if best[i + 1]: policy[s] = flat[best[i + 1] - 1][:3]
        wanted = again[0] if again else plain
        if wanted not in values: raise ValueError("no way to always get there with these methods")
        self.again = again
        return Plan(values[wanted], values, policy, wanted)

    @staticmethod
    def sensible(mine):
        """Drops methods with the same outcomes as a cheaper one."""
        best = {}
        for act in mine:
            key = frozenset((t, round(q, 9)) for t, q in act[2].items())
            if key not in best or act[3] < best[key][3]: best[key] = act
        return list(best.values())

    def possible(self, order, index, actions):
        """Keeps only the methods after which the goal can still always be reached."""
        alive = set(range(len(order)))
        while True:
            back, good = defaultdict(set), {i for i in alive if self.done(order[i])}
            for i in alive:
                actions[i] = [a for a in actions[i] if all(index[t] in alive for t in a[2])]
                for a in actions[i]:
                    for t in a[2]: back[index[t]].add(i)
            queue = list(good)
            while queue:
                for i in back[queue.pop()]:
                    if i not in good: good.add(i); queue.append(i)
            if good == alive: break
            alive = good
        for i in range(len(order)):
            if i not in alive: actions[i] = []

    # -- telling the player --

    def describe(self, state):
        rarity, affixes = state
        have = [self.wants[c].name + FLAG[f] for c, f in affixes if c < LOW]
        low = [self.wants[c - LOW].name.split(" / ")[0] + " but too low" + FLAG[f] for c, f in affixes if LOW <= c < JUNK]
        junk = Counter((c, f) for c, f in affixes if c >= JUNK)
        rest = [f"{n} useless {'low-level ' if c >= JUNK + WEAK else ''}{SIDES[self.side(c)].lower()}{'es' if n > 1 else ''}{FLAG[f]}" for (c, f), n in junk.items()]
        return f"{rarity.capitalize()}: " + ("; ".join(have + low + rest) or "no modifiers")

    def play(self, plan, start=None, runs=2000, steps=400000, seed=1):
        """Follows the plan many times: (sorted costs, average materials per success, [(state, action, visits per success)])."""
        rng, costs, used, seen, first = random.Random(seed), [], Counter(), Counter(), {}
        price = {}
        while len(costs) < runs and steps > 0:
            s, spent, mine, visits = start or plan.start, 0.0, Counter(), Counter()
            while not self.done(s):
                steps -= 1
                name, uses, outcomes = plan.policy[s]
                if name not in price: price[name] = self.base_price if "base" in uses else self.again[1] if name == AGAIN else self.price(uses)
                visits[s] += 1; first.setdefault(s, len(first)); mine.update(uses); spent += price[name]
                s = rng.choices(list(outcomes), list(outcomes.values()))[0]
            costs.append(spent); used += mine; seen += visits
        n = len(costs)
        return sorted(costs), {k: x / n for k, x in used.items()}, [(s, plan.policy[s][0], x / n) for s, x in sorted(seen.items(), key=lambda kv: first[kv[0]])]


@dataclass(frozen=True)
class _Option:
    code: int
    side: str
    group: object
