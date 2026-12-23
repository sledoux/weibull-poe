"""Crafting: finish what is worn, make something better from a plain base, or buy an item one step from done.

Adding up single modifiers only decides what to try. Everything reported is a whole item recalculated by PoB.
"""
import base64, gzip, json, random, re
from collections import Counter, defaultdict
from dataclasses import replace

from .. import crafting as craft
from ..changes import Change, Cost, Proposal
from ..craft_data import Reader, show
from ..crafting import FLOORS, SIDES, TIERS, Affix, Item, attempts, chance_within
from ..market import market

NAME = "crafting"
USEFUL = 0.008     # smallest score worth paying for (about 0.8%)
TRIAL, SAMPLES = 800, 6000  # simulated crafts: to choose between plans, and for the chosen ones
MOST_TRIES = 200   # plans that need more plain bases than this are not worth anyone's time
CHECKED = 16       # simulated successes recalculated by PoB per plan
PER_SLOT = 3       # proposals kept per slot and kind
BASE_PRICE = (0.0, 2.0, 10.0)  # allowance for a plain base, in Exalted Orbs: nobody publishes prices for those
QUALITY = 20
CATALYSTS = ["Flesh", "Neural", "Carapace", "Uul-Netol's", "Xoph's", "Tul's", "Esh's", "Chayula's", "Reaver", "Sibilant",
             "Skittering", "Adaptive", "Necrotic"]  # in PoB's order
ON_RARE = ("Perfect ", "Essence of Hysteria", "Essence of Delirium", "Essence of Horror", "Essence of Insanity",
           "Essence of the Abyss", "Essence of the Breach")  # the others turn Magic into Rare
MARKS = {"weapon": ("Crimson Iron", "Sanguine Iron", "Sovereign Iron"), "armour": ("Scarlet Hide", "Incurable Hide", "Undying Hide"),
         "belt": ("Scarlet Hide", "Incurable Hide", "Undying Hide"), "jewellery": ("Vermilion Gold", "Auric Gold", "Eternal Gold"),
         "jewel": (None, "Raw Bloodstone", None)}
BONES = {"weapon": "Jawbone", "armour": "Rib", "belt": "Collarbone", "jewellery": "Collarbone", "jewel": "Cranium"}
VIALS = {"weapon": ["Komaki"], "armour": ["Eldra"], "belt": ["Eldra", "Sevira"], "Amulet": ["Sevira"], "Ring": ["Rithva"]}
OMEN = {"Prefix": "Sinistral", "Suffix": "Dextral"}
NEEDS = ("FireResist", "ColdResist", "LightningResist", "ChaosResist", "EffectiveMovementSpeedMod")
LOCKS = "the new modifier is Fractured: that place is locked, and the item can never be Forgemarked again"


def propose(finder, options=None):
    return Crafter(finder, options or {}).run()


class Crafter:
    def __init__(self, finder, options):
        from ..free_fixes import MIN_SCORE, breaks_build, score
        self.f, self.breaks, self.least = finder, breaks_build, MIN_SCORE
        self.useful = max(MIN_SCORE, options.get("useful", USEFUL))
        self.score = lambda stats: score(stats, finder.base, finder.goal)
        self.market, self.base_price = options.get("market") or market(), options.get("base_price", BASE_PRICE)
        self.model, self.rng = options.get("model", "equal"), random.Random(options.get("seed", 1))
        self.reader, self.char = Reader(finder), finder.pob.lua.eval("build.characterLevel")

    def run(self):
        worn, empty = self.worn()
        gear = [w for w in worn if w.item.rarity == "RARE" and not w.item.corrupted]
        self.measure(gear, empty)
        out = self.quality(gear) + self.sockets(worn)
        for w in gear: out += self.steps(w) + self.scratch(w) + self.almost(w)
        for w in empty: out += self.scratch(w)
        kept = [p for p in self.f.judge(out) if p.score >= self.least]
        return sorted(kept, key=lambda p: -p.score * p.chance)

    def worn(self):
        """Items that can be taken apart, and empty jewel sockets seen as jewels without modifiers."""
        allocated, out, empty = self.f.pob.lua.eval("build.spec.allocNodes"), [], []
        for name, slot in self.f.pob.lua.eval("build.itemsTab.slots").items():
            name = str(name)
            if slot.nodeId and not allocated[slot.nodeId] or name.startswith(("Flask", "Charm")) or "Swap" in name: continue
            raw = self.f.pob.item(name)
            if raw:
                w = self.reader.read(name, raw)
                if w: out.append(w)
            elif slot.nodeId and not empty:  # sockets are alike to this module, so one is enough
                for colour in ("Ruby", "Emerald", "Sapphire"):
                    text = f"Rarity: RARE\nNew Jewel\n{colour}\nItem Level: 80\nImplicits: 0"
                    try: self.f.pob.equip({name: text})
                    except Exception: break  # a socket that takes no ordinary jewel
                    empty.append(self.reader.read(name, text))
        return sorted(out, key=lambda w: w.slot), empty

    # -- what each modifier is worth here --

    def item(self, w, affixes, head=None):
        return Change("item", "", (w.slot, w.text(affixes, head)))

    def allowed(self, w, mod):
        return mod.level * 0.8 <= self.char and mod.level <= w.item.level

    def pool(self, w, *sources):
        return sorted((m for s in sources for m in w.mods[s] if self.allowed(w, m)), key=lambda m: m.id)

    def measure(self, gear, empty):
        """w.value: loss without each affix. w.swap: one new modifier in place of the worst affix on its side (or in an
        open place). w.one: a plain base with a single modifier."""
        first = [(w, a, self.item(w, [b for b in w.item.affixes if b is not a])) for w in gear for a in w.item.affixes]
        first += [(w, None, self.item(w, [], self.plain_head(w))) for w in gear + empty]
        for w in gear + empty: w.value, w.junk, w.one, w.swap = {}, {}, {}, {}
        for (w, a, _), r in zip(first, self.f.try_all([x[2] for x in first])):
            if a is None: w.plain = r
            else: w.value[id(a)] = (-self.score(r), r)
        for w in gear + empty:
            for side in SIDES:
                loose = [a for a in w.item.affixes if a.mod.side == side and not a.fractured]
                if loose: w.junk[side] = min(loose, key=lambda a: w.value[id(a)][0])
        # Best tier of each family first; lower tiers only where that one does something.
        def single(w, m): return w.one, m, self.item(w, [Affix(m)], self.plain_head(w))
        def swapped(w, m):
            rest = self.rest(w, m.side)
            return (w.swap, m, self.item(w, rest + [Affix(m)])) if rest is not None and m.group not in {a.mod.group for a in rest} else None
        def run(todo):
            todo = [t for t in todo if t]
            for (into, m, _), r in zip(todo, self.f.try_all([t[2] for t in todo])): into[m] = r
        ones = [(w, ms) for w in gear + empty for ms in self.families(w, "Item", "Desecrated")]
        swaps = [(w, ms) for w in gear for ms in self.families(w, "Item", "Desecrated", "Bloodmarked")]
        run([single(w, ms[0]) for w, ms in ones] + [swapped(w, ms[0]) for w, ms in swaps]
            + [swapped(w, m) for w in gear for m in {m for _, m in w.essences + w.emotions if self.allowed(w, m)}])
        run([single(w, ms[-1]) for w, ms in ones if len(ms) > 1 and any(abs(w.one[ms[0]][0].get(k, 0) - v) > 1e-6 for k, v in w.plain[0].items() if isinstance(v, float))]
            + [swapped(w, m) for w, ms in swaps if ms[0] in w.swap and self.good(w.swap[ms[0]]) for m in ms[1:]])

    def families(self, w, *sources):
        """Each kind of modifier as a list of its tiers, best first."""
        out = defaultdict(list)
        for m in self.pool(w, *sources): out[m.side, m.group, m.source].append(m)
        return [sorted(ms, key=lambda m: -m.level) for ms in out.values()]

    def rest(self, w, side):
        """The worn affixes that stay when something is added on that side, or None if nothing there can go."""
        if w.item.open(side): return list(w.item.affixes)
        junk = w.junk.get(side)
        return None if junk is None else [a for a in w.item.affixes if a is not junk]

    def plain_head(self, w):
        """The same base without catalysts, which a new item would not have."""
        return [l for l in w.head if not l.startswith("Catalyst")]

    def good(self, stats):
        return self.score(stats) >= self.useful and not self.breaks(stats, self.f.base)

    def lost(self, w, affixes, new=()):
        """Why giving these up for `new` is a judgement call."""
        out = []
        for a in affixes:
            if a.mod.group in {m.group for m in new}: continue
            loss, stats = w.value[id(a)]
            if any(self.reader.unread(l) for l in a.mod.lines): out.append(f"PoB cannot read what you give up: {show(a.mod)}")
            elif not a.mod.tags & {"resistance", "attribute"} and not self.f.measured(stats):
                out.append(f"PoB's numbers do not show what you give up: {show(a.mod)}")
        return out

    def cost(self, items, note=""):
        """Price of one of each, or likely=None when any price is missing."""
        prices = {n: self.market.price(n) for n in items}
        missing, thin = [n for n in items if prices[n] is None], [n for n in items if self.market.thin(n)]
        if missing: return Cost(0, None, 0, "no price for " + ", ".join(dict.fromkeys(missing)))
        total = sum(prices[n] for n in items)
        note += f"; rarely traded, so uncertain: {', '.join(dict.fromkeys(thin))}" if thin else ""
        return Cost(total, total, total * (1.5 if thin else 1), self.market.basis() + note)

    # -- 1. finishing what is worn --

    def quality(self, gear):
        found = []
        for w in gear:
            i, refined = w.info, "Refined " if w.item.jewel else ""
            if i["type"] in ("Ring", "Amulet", "Jewel"):
                most = QUALITY + 20 * any("to maximum quality" in l.lower() for a in w.item.affixes for l in a.mod.lines)
                for n, name in enumerate(CATALYSTS, 1):
                    have = i["catalystQuality"] if i["catalyst"] == n else 0
                    if have >= most: continue
                    head = self.plain_head(w)
                    at = next(n for n, l in enumerate(head) if l.startswith("Item Level: "))
                    head[at:at] = [f"Catalyst: {name}", f"CatalystQuality: {most}"]
                    found.append((w, f"{refined}{name} Catalyst", have, most, w.text(w.item.affixes, head), i["catalyst"] not in (0, n)))
            elif i["maxQuality"] > i["quality"]:
                tool = "Armourer's Scrap" if i["armour"] else "Arcanist's Etcher" if i["type"] in ("Wand", "Staff", "Sceptre") else "Blacksmith's Whetstone"
                found.append((w, tool, i["quality"], i["maxQuality"], self.f.pob.api.edited_item(w.slot, None, i["maxQuality"]), False))
        best = defaultdict(list)
        for c, r in zip(found, self.f.try_all([Change("item", "", (c[0].slot, c[4])) for c in found])):
            if self.score(r) >= self.least and not self.breaks(r, self.f.base): best[c[0].slot].append((self.score(r), c))
        out = []
        for ranked in best.values():
            for _, (w, tool, have, most, text, replaces) in sorted(ranked, key=lambda x: -x[0])[:PER_SLOT]:
                uses, one = most - have, self.cost([tool], f"; assumes 1% quality per {tool} on a Rare (not confirmed)")
                cost = one if one.likely is None else Cost(uses / 5 * one.low, uses * one.likely, uses * one.high, one.basis)
                out.append(Proposal(NAME, f"{w.slot}: {tool} to {most}% quality", [Change("item", "quality", (w.slot, text))], cost,
                    [f"Use up to {uses} of them on your {w.info['base']}." + (" This removes the quality it has now." if replaces else ""),
                     "It always works, so there is no failure."]))
        return out

    def sockets(self, worn):
        """A missing first socket (second on body armour and two-handed weapons) with the best rune whose price is known."""
        trials, best = [], {}
        for w in worn:
            i = w.info
            most = min(2 if i["type"] == "Body Armour" or "two_hand_weapon" in i["tags"] else 1, i["socketLimit"])
            if w.item.corrupted or i["sockets"] >= most: continue
            head = [l for l in w.head if not l.startswith(("Sockets: ", "Rune: "))]
            runes = [l for l in w.head if l.startswith("Rune: ")] + ["Rune: None"] * i["sockets"]
            at = next(n for n, l in enumerate(head) if l.startswith("LevelReq"))
            for rune in i["options"] or []:
                if self.market.price(rune) is None: continue
                lines = ["Sockets:" + " S" * (i["sockets"] + 1)] + runes[:i["sockets"]] + [f"Rune: {rune}"]
                text = w.text(w.item.affixes, head[:at] + lines + head[at:])
                trials.append((w, rune, text))
        for t, r in zip(trials, self.f.try_all([Change("item", "", (w.slot, text)) for w, _, text in trials])):
            if not self.breaks(r, self.f.base) and self.score(r) > best.get(t[0].slot, (0,))[0]: best[t[0].slot] = (self.score(r), t)
        return [Proposal(NAME, f"{w.slot}: add a socket with {rune}", [Change("item", "socket", (w.slot, text))],
                         self.cost(["Artificer's Orb", rune]),
                         [f"Use an Artificer's Orb on it, then socket {rune}.", "It always works, so there is no failure."])
                for _, (w, rune, text) in best.values()]

    def kind(self, w):
        t = w.info["type"]
        return ("jewel" if w.item.jewel else "belt" if t == "Belt" else "jewellery" if t in ("Ring", "Amulet") else
                "armour" if w.info["armour"] else "weapon")

    def steps(self, w):
        """One craft on the item itself, per method, on whichever side it helps."""
        out, item, slot, kind = [], w.item, w.slot, self.kind(w)
        mods, both = self.pool(w, "Item"), self.pool(w, "Item", "Desecrated")
        rank = lambda m: self.score(w.swap[m]) if m in w.swap and self.good(w.swap[m]) else None
        for side in SIDES:
            rest = self.rest(w, side)
            if rest is None: continue
            after, room, junk = replace(item, affixes=tuple(rest)), bool(item.open(side)), w.junk.get(side)
            by_model = lambda pool, floor: {k: craft.odds(after, pool, side, floor, k) for k in craft.MODELS}
            aim = [] if item.open() == [side] else [f"Omen of {OMEN[side]} "]  # only needed if the other side has room or can be hit
            if room:
                for tier, name in enumerate(TIERS):
                    out.append(self.gamble(w, rest, by_model(mods, FLOORS["exalt"][tier]), [name + "Exalted Orb"] + [o + "Exaltation" for o in aim],
                        f"{slot}: {name}Exalted Orb on the open {side.lower()}", "you lose nothing, but the place is taken by something of no use."))
            else:
                text, gone = show(junk.mod), self.lost(w, [junk])
                fail = f"you lose \"{text}\" and get something of no use"
                bench = "Take it off, use {} on \"" + text + "\", then reforge it at Varric's Reforging Bench. Mark any other modifier you do not want first: an item can only be reforged once."
                if not junk.desecrated and not item.has("fractured"):
                    for tier, mark in enumerate(MARKS[kind]):
                        if mark and (tier or item.level <= 64):
                            out.append(self.gamble(w, rest, by_model(mods, FLOORS["forgemark"][tier]), [mark], f"{slot}: reforge \"{text}\" with {mark}",
                                fail + " that is locked in for good.", gone + [LOCKS], bench.format(mark)))
                    blood = self.pool(w, "Bloodmarked") if side == "Suffix" else []
                    for vial in VIALS.get(w.info["type"], VIALS.get(kind, [])) if blood else []:
                        out.append(self.gamble(w, rest, by_model(blood, 0), [f"Bloodvial of {vial}"], f"{slot}: bloodmark \"{text}\"",
                            fail + " that is locked in for good.", gone + [LOCKS], bench.format(f"a Bloodvial of {vial}")))
                if craft.lowest(item) is junk:
                    for tier in (1, 2):
                        orb = TIERS[tier] + "Chaos Orb"
                        out.append(self.gamble(w, rest, by_model(mods, FLOORS["chaos"][tier]), [orb, "Omen of Whittling"], f"{slot}: replace \"{text}\" with a {orb}",
                            fail + ".", gone + ["it rerolls part of the item you wear"], f"Activate an Omen of Whittling and use a {orb}: it removes the lowest-level modifier, which is this one."))
            if not item.has("desecrated"):
                hit = 1.0 if room else craft.chance_remove(item, junk, side)
                doubts = [] if room else self.lost(w, [junk]) + [f"it removes a random {side.lower()} first: only {100 * hit:.0f}% to hit the one worth losing"]
                for tier, name in ((1, "Preserved"), (2, "Ancient")):
                    if tier == 2 and kind == "jewel": continue
                    p = {k: {m: hit * x for m, x in craft.reveal_odds(after, both, rank, side, FLOORS["bone"][tier], k).items()} for k in craft.MODELS}
                    out.append(self.gamble(w, rest, p, [f"{name} {BONES[kind]}"] + [o + "Necromancy" for o in aim], f"{slot}: desecrate with {'an' if tier == 2 else 'a'} {name} {BONES[kind]} for a {side.lower()}",
                        "none of the three options is of use" + ("; you lose nothing but the place." if room else ", or a good modifier was removed."), doubts,
                        note="Reveal it at the Well of Souls and take the best option. The options are assumed to be drawn from ordinary and desecrated modifiers alike."))
            if not room and not item.has("crafted"):
                for name, m in w.essences + w.emotions:
                    if m.side != side or m not in w.swap or (not item.jewel and not name.startswith(ON_RARE)): continue
                    # No omen limits what a liquid emotion removes.
                    pool = [a for a in craft.removable(item, None if item.jewel else side) if side in craft.without(item, a).open()
                            and m.group not in {b.mod.group for b in craft.without(item, a).affixes}]
                    if junk not in pool: continue
                    hit = 1 / len(pool)
                    out.append(self.gamble(w, rest, {k: {m: hit} for k in craft.MODELS}, [name] + ([] if item.jewel else [f"Omen of {OMEN[side]} Crystallisation"]),
                        f"{slot}: {name} over \"{show(junk.mod)}\"", "the new modifier is certain, but it replaced a better one.",
                        self.lost(w, [junk]) + [f"only {100 * hit:.0f}% to replace the modifier worth losing"], exact=True))
        return self.best([p for p in out if p])

    def gamble(self, w, rest, odds, items, title, fail, doubts=(), first=None, note=None, exact=False):
        """Proposal for one use of `items`, given {model: {modifier: chance}}. It shows the middle useful result."""
        p = odds[self.model]
        wins = sorted((m for m in p if p[m] > 1e-9 and m in w.swap and self.good(w.swap[m])), key=lambda m: self.score(w.swap[m]))
        if not wins: return None
        chance, run = sum(p[m] for m in wins), 0.0
        for typical in wins:
            run += p[typical]
            if run >= chance / 2: break
        spread = [sum(q.get(m, 0) for m in wins) for q in odds.values()]
        how = [first or f"Use {items[0]}" + (f" with {items[1]} active." if len(items) > 1 else ".")] + ([note] if note else [])
        how += [f"Chance of a useful result: {self.percent(chance)}, " + ("exact if every modifier that can make room is equally likely to go." if exact else
                f"an estimate ({self.percent(min(spread))} to {self.percent(max(spread))} under other assumptions): real odds are not published, so {craft.MODELS[self.model]}."),
                "Useful results, best first: " + "; ".join(list(dict.fromkeys(show(m) for m in reversed(wins)))[:6]) + ". The numbers shown are for the middle one.",
                f"If it fails, {fail}"]
        change = Change("item", show(typical), (w.slot, w.text(rest + [Affix(typical)])), list(typical.lines))
        out = Proposal(NAME, title, [change], self.cost(items, "; one attempt"), how, [], list(doubts), min(1.0, chance))
        out.score = self.score(w.swap[typical])
        return out

    @staticmethod
    def percent(p):
        return f"{100 * p:.0f}%" if p >= 0.1 else f"{100 * p:.1f}%"

    def best(self, proposals):
        """Those with the most expected gain, taking turns with those that get it cheapest."""
        gain = lambda p: p.score * p.chance
        top = sorted(proposals, key=lambda p: -gain(p))
        cheap = sorted((p for p in proposals if p.cost.likely is not None), key=lambda p: -gain(p) / (5 + p.cost.likely))
        out = []
        for pair in zip(top, cheap + top):
            for p in pair:
                if all(p is not q for q in out): out.append(p)
        return out[:PER_SLOT]

    # -- 2. from a plain base --

    def values(self, w):
        """({modifier: score it adds}, {modifier: how much of each need it covers}, needs, score of the plain base)."""
        base, plain = self.f.base[0], w.plain[0]
        def cover(p):
            out = {k: p[k] for k in NEEDS}
            for a in ("Str", "Dex", "Int"): out[a] = -max(0, p["Req" + a] - p[a])
            return out
        want, have = cover(base), cover(plain)
        needs = {k: want[k] - have[k] for k in want if want[k] - have[k] > 1e-6}
        start = self.score(w.plain)
        covers = {m: {k: cover(r[0])[k] - have[k] for k in needs} for m, r in w.one.items()}
        value = {m: self.score(r) - start for m, r in w.one.items()}
        for ms in self.families(w, "Item", "Desecrated"):  # tiers in between, by their numbers
            high, low = ms[0], ms[-1]
            for m in ms[1:]:
                if low not in value: value[m], covers[m] = value[high], covers[high]  # no effect at any tier
                elif m not in value:
                    size = {x: sum(float(n) for n in re.findall(r"[\d.]*\d", show(x))) for x in (high, m, low)}
                    t = (size[m] - size[low]) / (size[high] - size[low]) if size[high] != size[low] else 1.0
                    value[m] = value[low] + t * (value[high] - value[low])
                    covers[m] = {k: covers[low][k] + t * (covers[high][k] - covers[low][k]) for k in needs}
        return value, covers, needs, start

    def enough(self, w, mods):
        """Do these modifiers together look useful? Only an estimate to pick what PoB should recalculate."""
        value, covers, needs, start = w.values
        return start + sum(value.get(m, 0) for m in mods) >= self.useful and \
            all(sum(covers[m][k] for m in mods if m in covers) >= n - 1e-6 for k, n in needs.items())

    def finishing(self, w):
        """What a new item needs before it matches the worn one's quality, sockets and anointment."""
        i, items = w.info, []
        if i["quality"] and i["type"] not in ("Ring", "Amulet", "Jewel"):
            items += ["Armourer's Scrap" if i["armour"] else "Arcanist's Etcher" if i["type"] in ("Wand", "Staff", "Sceptre") else "Blacksmith's Whetstone"] * i["quality"]
        items += ["Artificer's Orb"] * i["sockets"] + [l[6:] for l in w.head if l.startswith("Rune: ") and l != "Rune: None"]
        names = [e["name"] for e in self.f.pob.lua.eval("data.emotions").values() if not e.radiusJewel] if i.get("anoint") else []
        return items + [next((n for n in names if n.endswith(" " + part)), part) for part in i.get("anoint") or []]

    def scratch(self, w):
        w.values = value, covers, needs, _ = self.values(w)
        helps = {m for m in value if value[m] >= self.useful / 2 or any(x > 0 for x in covers[m].values())}
        mods, kind = self.pool(w, "Item"), self.kind(w)
        ids = {m.id for m in mods}
        essences = sorted(((n, m) for n, m in w.essences if not n.startswith(ON_RARE) and m.id in ids and m in helps), key=lambda e: -value.get(e[1], 0))
        essences = list({m.group: (n, m) for n, m in reversed(essences)}.values())[-2:]
        bone = "Preserved " + BONES[kind]
        plans = [(tiers, keep, e, b) for tiers in ([(0, 0, 0, 0)] if w.item.jewel else [(1, 1, 1, 1), (2, 1, 2, 1)]) for keep in (1, 2)
                 for e in [None] + essences for b in (None, bone)]
        tried = []
        for plan in plans:
            if None in [self.market.price(n) for n in ([plan[2][0]] if plan[2] else []) + ([bone] if plan[3] else [])]: continue
            wins, spent, _ = self.simulate(w, plan, TRIAL, self.model, helps)
            if len(wins) > TRIAL / MOST_TRIES / 2: tried.append((spent / len(wins), plan))
        out = []
        for _, plan in sorted(tried, key=lambda t: t[0])[:2]:
            p = self.plan(w, plan, helps)
            if p: out.append(p)
        return sorted(out, key=lambda p: (p.cost.likely is None, p.cost.likely))[:1]

    def simulate(self, w, plan, count, model, helps):
        """([modifiers of each success], total cost, currency used) for `count` plain bases taken through the plan."""
        tiers, keep, essence, bone = plan
        value, covers, needs, start = w.values
        mods, both = self.pool(w, "Item"), self.pool(w, "Item", "Desecrated")
        limit = 2 if w.item.jewel else 3
        weight = {False: craft.family_weights(mods, model), True: craft.family_weights(both, model)}
        pools = {}
        def pick(floor, have, room, bones=False):
            if (floor, bones) not in pools:
                pool = craft.legal(both if bones else mods, w.item.level, floor)
                total, sums = 0.0, []
                for m in pool: total += weight[bones][m]; sums.append(total)
                pools[floor, bones] = pool, sums
            pool, sums = pools[floor, bones]
            taken, sides = {m.group for m in have}, Counter(m.side for m in have)
            for _ in range(200):  # drawing again until it fits gives the same odds as removing what does not
                m = self.rng.choices(pool, cum_weights=sums)[0]
                if m.group not in taken and sides[m.side] < room: return m
        top = {s: max([value[m] for m in value if m.side == s] + [0]) for s in SIDES}
        hope = lambda have: start + sum(value.get(m, 0) for m in have) + sum((limit - sum(m.side == s for m in have)) * top[s] for s in SIDES) >= self.useful
        names = [TIERS[t] + n for t, n in zip(tiers, ("Orb of Transmutation", "Orb of Augmentation", "Regal Orb", "Exalted Orb"))]
        used, wins = Counter(), []
        for _ in range(count):
            used["base"] += 1; used[names[0]] += 1
            have = [pick(FLOORS["transmute"][tiers[0]], [], 1)]
            if keep == 2 and have[0] not in helps: continue
            used[names[1]] += 1
            have.append(pick(FLOORS["augment"][tiers[1]], have, 1))
            if sum(m in helps for m in have) < keep: continue
            if essence:
                if essence[1].group in {m.group for m in have}: continue
                used[essence[0]] += 1; have.append(essence[1])
            else:
                used[names[2]] += 1; have.append(pick(FLOORS["regal"][tiers[2]], have, limit))
            while len(have) < 2 * limit and hope(have) and not self.enough(w, have):
                if bone and len(have) == 2 * limit - 1:
                    used[bone] += 1
                    options = [pick(FLOORS["bone"][1], have, limit, True) for _ in range(craft.REVEALED)]
                    # Three different options would do slightly better than this.
                    m = max((o for o in options if o), key=lambda o: (self.enough(w, have + [o]), value.get(o, 0)), default=None)
                else:
                    used[names[3]] += 1; m = pick(FLOORS["exalt"][tiers[3]], have, limit)
                if m is None: break
                have.append(m)
            if self.enough(w, have): wins.append(have)
        return wins, sum(n * (self.market.price(k) or 0) for k, n in used.items() if k != "base") + used["base"] * self.base_price[1], used

    def plan(self, w, plan, helps):
        wins, spent, used = self.simulate(w, plan, SAMPLES, self.model, helps)
        sample = self.rng.sample(wins, min(CHECKED, len(wins)))
        results = [(self.score(r), have) for have, r in zip(sample, self.f.try_all([self.item(w, [Affix(m) for m in have], self.plain_head(w)) for have in sample])) if self.good(r)]
        if not results: return None
        real = len(results) / len(sample)  # share of the estimated successes that PoB confirms
        chance = real * len(wins) / SAMPLES
        if chance < 1 / MOST_TRIES: return None
        others = [chance] + [real * len(self.simulate(w, plan, SAMPLES // 3, k, helps)[0]) / (SAMPLES // 3) for k in craft.MODELS if k != self.model]
        typical = sorted(results, key=lambda r: r[0])[(len(results) - 1) // 2][1]
        tiers, keep, essence, bone = plan
        currency = [k for k in used if k != "base"]
        finish, each = self.cost(self.finishing(w)), spent / SAMPLES
        tries, worst = max(1, round(attempts(chance))), min(others)
        cost = self.cost(currency, f"; plus {self.base_price[1]:g} ex assumed per plain base (not a market price); failures sell for nothing")
        if cost.likely is not None and finish.likely is not None:
            low = each - self.base_price[1] + self.base_price[0]
            high = attempts(worst, 0.9) * (each - self.base_price[1] + self.base_price[2]) if worst > 0 else 10 * tries * each
            cost = Cost(low + finish.low, tries * each + finish.likely, high + finish.high, cost.basis)
        else:
            cost = Cost(0, None, 0, cost.basis if cost.likely is None else finish.basis)
        t = [TIERS[t] for t in tiers]
        how = [f"Get plain (white) items of the base {w.info['base']}, item level {w.item.level} or higher; about {tries} in all.",
               f"{t[0]}Orb of Transmutation" + (", stop if the modifier is not on the list below" if keep == 2 else "") + f"; then {t[1]}Orb of Augmentation. Go on only with {keep} from the list.",
               (f"{essence[0]} for a certain {show(essence[1])}" if essence else f"{t[2]}Regal Orb") + ".",
               f"{t[3]}Exalted Orbs until it is good enough or cannot be any more" + (f"; for the last place use a {bone} and the Well of Souls" if bone else "") + ".",
               "Modifiers to look for: " + "; ".join(self.wanted(w, helps)) + ".",
               f"The numbers shown are for the middle result: {'; '.join(show(m) for m in typical)}.",
               f"One base works out {self.percent(chance)} of the time, an estimate ({self.percent(min(others))} to {self.percent(max(others))} under other assumptions): real odds are not published, so {craft.MODELS[self.model]}. Expect to spend {each:.0f} ex per base.",
               f"If it fails, the base is worthless and you start again; what you wear is not touched. The likely cost is for {tries} tries, which works {self.percent(chance_within(chance, tries))} of the time."]
        if self.finishing(w): how.append("The cost includes matching the quality, runes and anointment you have now.")
        change = Change("item", "crafted item", (w.slot, w.text([Affix(m) for m in typical], self.plain_head(w))), [l for m in typical for l in m.lines], [show(a.mod) for a in w.item.affixes])
        return Proposal(NAME, f"{w.slot}: craft a {w.info['base']} from a plain base", [change], cost, how, [], self.lost(w, w.item.affixes, typical), chance_within(chance, tries))

    def wanted(self, w, helps, most=8):
        """The best modifier families, each by its lowest helpful tier."""
        value, families = w.values[0], defaultdict(list)
        for m in helps:
            if m.source == "Item": families[m.side, m.group].append(m)
        ranked = sorted(families.values(), key=lambda ms: -max(value[m] for m in ms))[:most]
        return [show(min(ms, key=lambda m: m.level)) + (" or better" if len(ms) > 1 else "") for ms in ranked]

    # -- 3. one step from done --

    def almost(self, w):
        """An item to buy that lacks one modifier. The seller's price is unknown: only the player can look that up."""
        value, covers, needs, start = w.values
        families, limit, kind = defaultdict(list), 2 if w.item.jewel else 3, self.kind(w)
        for m in self.pool(w, "Item"): families[m.side, m.group].append(m)
        for depth in ((0,) if w.item.jewel else (3, 2, 1, 0)):  # tiers below the best: common ones first
            pool = [sorted(ms, key=lambda m: -m.level)[min(depth, len(ms) - 1)] for ms in families.values()]
            chosen, left = [], dict(needs)
            while len(chosen) < 2 * limit and not self.enough(w, chosen):
                free = [m for m in pool if m.group not in {c.group for c in chosen} and sum(c.side == m.side for c in chosen) < limit]
                gain = lambda m: value[m] + 0.1 * sum(min(covers[m][k], left[k]) / needs[k] for k in left if left[k] > 0)
                m = max(free, key=gain, default=None)
                if m is None or gain(m) <= 0: break
                chosen.append(m)
                for k in left: left[k] -= covers[m][k]
            if len(chosen) > 1 and self.enough(w, chosen):
                p = self.finish_bought(w, chosen, kind)
                if p: return [p]
        return []

    def finish_bought(self, w, chosen, kind):
        mods, both, best = self.pool(w, "Item"), self.pool(w, "Item", "Desecrated"), None
        for missing in chosen:
            rest = [m for m in chosen if m is not missing]
            item, side = Item(w.item.level, "RARE", tuple(Affix(m) for m in rest), w.item.jewel), missing.side
            rank = lambda m, rest=rest: w.values[0].get(m, 0) if self.enough(w, rest + [m]) else None
            for tool, omen in ((f"Preserved {BONES[kind]}", "Necromancy"), ("Exalted Orb" if w.item.jewel else "Greater Exalted Orb", "Exaltation")):
                p = {k: craft.reveal_odds(item, both, rank, side, 0, k) if omen == "Necromancy" else
                     craft.odds(item, mods, side, 0 if w.item.jewel else FLOORS["exalt"][1], k) for k in craft.MODELS}
                chance = sum(x for m, x in p[self.model].items() if rank(m) is not None)
                cost = self.cost([tool, f"Omen of {OMEN[side]} {omen}"], "; crafting only")
                if chance > 0 and (best is None or chance > best[0]): best = chance, rest, side, tool, omen, p, cost, rank
        if best is None: return None
        _, rest, side, tool, omen, p, cost, rank = best
        maybe = [m for m in p[self.model] if p[self.model][m] > 1e-9 and rank(m) is not None]
        results = self.f.try_all([self.item(w, [Affix(m) for m in rest + [m]], self.plain_head(w)) for m in maybe])
        wins = sorted(((self.score(r), m) for m, r in zip(maybe, results) if self.good(r)), key=lambda x: x[0])
        if not wins: return None
        spread = [sum(q.get(m, 0) for _, m in wins) for q in p.values()]
        chance, run = sum(p[self.model][m] for _, m in wins), 0.0
        for _, typical in wins:
            run += p[self.model][typical]
            if run >= chance / 2: break
        low = cost.likely or 0
        cost = Cost(low, None, low, f"the item's price is unknown, look it up with the link; finishing it: {cost.basis}")
        how = [f"Buy a Rare {w.info['base']} (item level {w.item.level}+, not corrupted) with an open {side.lower()} and: " + "; ".join(show(m) for m in rest) + ".",
               f"Use a {tool} with an Omen of {OMEN[side]} {omen} active" + (", and take the best option at the Well of Souls (not possible if it is already desecrated)." if omen == "Necromancy" else "."),
               "Useful results, best first: " + "; ".join(list(dict.fromkeys(show(m) for _, m in reversed(wins)))[:6]) + ". The numbers shown are for the middle one, with middling rolls.",
               f"Chance of a useful result: {self.percent(chance)}, an estimate ({self.percent(min(spread))} to {self.percent(max(spread))} under other assumptions): real odds are not published, so {craft.MODELS[self.model]}.",
               "If it fails, you have paid for an item that is not better than yours; what you wear is not touched."]
        if self.finishing(w): how.append("It also needs the quality, runes and anointment you have now, which are not in this cost.")
        change = Change("item", "bought and finished", (w.slot, w.text([Affix(m) for m in rest + [typical]], self.plain_head(w))),
                        [l for m in rest + [typical] for l in m.lines], [show(a.mod) for a in w.item.affixes])
        return Proposal(NAME, f"{w.slot}: buy a {w.info['base']} missing one {side.lower()} and finish it", [change], cost, how,
                        [self.link(w, rest, side)], self.lost(w, w.item.affixes, rest + [typical]), min(1.0, chance))

    def link(self, w, rest, side):
        """Trade search for the player to open, in the format PoB 0.27 uses. Nothing here contacts the trade site."""
        stats = [{"id": f"pseudo.pseudo_number_of_empty_{side.lower()}_mods", "value": {"min": 1}}]
        for m in rest:
            for hash_, line in m.hashes:
                lowest = re.search(r"\(?(-?[\d.]+)", line)
                stats.append({"id": f"explicit.stat_{hash_}"} | ({"value": {"min": float(lowest[1])}} if lowest else {}))
        query = {"status": {"option": "online"}, "type": w.info["base"], "stats": [{"type": "and", "filters": stats}],
                 "filters": {"type_filters": {"filters": {"rarity": {"option": "rare"}, "ilvl": {"min": w.item.level}}},
                             "misc_filters": {"filters": {"corrupted": {"option": "false"}}}}}
        packed = base64.urlsafe_b64encode(gzip.compress(json.dumps(query).encode(), mtime=0)).decode()
        league = (self.market.league or "Standard").replace(" ", "%20")
        return f"https://www.pathofexile.com/trade2/search/{league}/{packed}"
