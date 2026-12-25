"""Gear: rare items to look for in each slot, and uniques, alone or together with one other change.

Rares: every affix is measured on a blank item, the measurements pick promising combinations that keep what the build
needs, and those are recalculated as whole items. Everything reported comes from such a recalculation.

options: league (for trade links), slots, uniques, pairs, enablers (False switches a part off).
"""
import re
from itertools import combinations
from math import log
from pathlib import Path

from .. import free_fixes as ff
from .. import trade_links
from ..changes import Change, Cost, Proposal

NAME = "gear"
ARMOUR = ["Helmet", "Body Armour", "Gloves", "Boots"]
SLOTS = ["Weapon 1", "Weapon 2"] + ARMOUR + ["Amulet", "Ring 1", "Ring 2", "Belt"]
WEAPONS = ["One Hand Sword", "One Hand Axe", "One Hand Mace", "Spear", "Flail", "Dagger", "Claw", "Wand", "Sceptre", "Bow", "Crossbow",
           "Staff", "Talisman", "Trap", "Two Hand Sword", "Two Hand Axe", "Two Hand Mace"]
OFFHANDS = ["Shield", "Focus", "Quiver"]
RESISTS = ["Fire", "Cold", "Lightning", "Chaos"]
ATTRS = ["Str", "Dex", "Int"]
# ambition: (affixes that matter, how far below the best tier when a mod has eight of them)
AMBITION = {"modest": (4, 3), "good": (5, 2), "excellent": (6, 1)}
GENESIS = {"modest": 1, "good": 2, "excellent": 2}  # affixes from Breach's Genesis Tree on one item, all from one branch: they are scarce
CLUSTERS = 3        # kinds of base per slot that get their affixes measured
UNIQUES_KEPT = 14   # single uniques reported at most
PAIRS_KEPT = 5
SYNERGY = 0.01      # a combination must beat its parts by this much score to be reported
KEEP = re.compile(r"FightDPS|AllyLife|TotalEHP|MaximumHitTaken$|Resist$|ResistTotal$|^(Req)?(Str|Dex|Int)$|RequirementsOn|SpiritUnreserved$"
                  r"|EffectiveMovementSpeedMod|^Life$|^ManaUnreserved$|^(Life|Mana)RegenRecovery$|^StunThreshold$")
IGNORES_REQ = re.compile(r"Ignore Strength Requirements (of main hand|to equip Melee)")
TRIVIAL = re.compile(r"increased [\w ]*Damage$|^Adds .* Damage|Light Radius|Rarity|Gold|Accuracy|Attribute Requirements|Bonded:|to maximum Mana|Requirement$|Thorns", re.I)
DOWNSIDE = re.compile(r"\b(reduced|less|cannot|can't|lose|no|sacrific\w*|instead|destroy\w*|unaffected|disabled|only|hindered)\b|damage taken|take ", re.I)


# -- measuring --------------------------------------------------------------------------------

def _measure(finder, changes):
    try:
        player, minion, dropped = finder.pob.equip(changes)
    except Exception:  # PoB says the item does not go there
        return None
    slim = lambda d: {k: v for k, v in d.items() if KEEP.search(k)}
    return slim(player), slim(minion), dropped


def _measure_job(steps, sets):
    ff._work(steps, [])  # catch up with the main process
    return [_measure(ff._worker, s) for s in sets]


def _with_items(finder, items, changes):
    """Each change on its own on top of some items already swapped in."""
    saved = finder.pob.api.save()
    try:
        for slot, text in items.items():
            finder.pob.api.apply_item(slot, text)
        return [tuple({k: v for k, v in d.items() if KEEP.search(k)} for d in finder.try_change(c)[:2]) + (False,) for c in changes]
    finally:
        finder.pob.api.restore(saved)


def _with_items_job(steps, items, changes):
    ff._work(steps, [])
    return _with_items(ff._worker, items, changes)


def _spread(finder, items, job, local, size):
    if not finder.pool or len(items) < 8:
        return local(items)
    steps = [Change(c.kind, "", c.args) for c in finder.steps]
    jobs = [finder.pool.submit(*job(steps, items[i:i + size])) for i in range(0, len(items), size)]
    return [r for j in jobs for r in j.result()]


class Gear:
    def __init__(self, finder, options):
        self.f, self.options = finder, options
        pob = finder.pob
        self.lua = pob.lua.execute((Path(__file__).parent.parent / "gear.lua").read_text("utf-8"))
        self.league = options.get("league") or trade_links.LEAGUE
        self.exact = options.get("exact") or trade_links.Exact(finder.pob, self.league)
        self.worn = {s: ff.plain(self.lua.worn(s)) for s in SLOTS}
        self.slots = list(options.get("slots") or SLOTS)
        self.base = _measure(finder, {})
        self.ignores = self.ignores_requirements({})
        self.weights, self.killer = ff.weights(finder.goal)
        self.objectives = {"best overall": self.weights, "weakest hit": (0.1, 0.2, 0.7)}
        self.needs = self.requirements()
        self.zero = self.vector(self.base)
        self.weak = 2 + ff.HITS.index(self.killer) if self.killer else min(range(2, 7), key=lambda i: self.zero[i])
        self.stats_known = {k for k, _ in self.lua.trade_stats().items()}

    def measure(self, sets):
        return _spread(self.f, sets, lambda steps, part: (_measure_job, steps, part), lambda all_: [_measure(self.f, s) for s in all_], 12)

    # -- what the build needs ------------------------------------------------------------------

    def ignores_requirements(self, changes):
        texts = [changes[s] if s in changes else (self.worn[s] or {}).get("text") for s in SLOTS]
        return any(t and IGNORES_REQ.search(t) for t in texts)

    def requirements(self):
        """[(which stats, key, least value)] that a new item set has to reach."""
        p, m, _ = self.base
        out = [(0, r + "ResistTotal", p[r + "Resist"]) for r in RESISTS]
        out += [(0, a, min(p[a], p.get("Req" + a, 0))) for a in ATTRS]
        out += [(0, "SpiritUnreserved", min(0, p["SpiritUnreserved"])), (0, "EffectiveMovementSpeedMod", p["EffectiveMovementSpeedMod"])]
        out += [(0, k, 0.97 * v) for k, v in sorted(p.items()) if k.startswith("AllyLife")]
        if m.get("Life"):
            out += [(1, r + "ResistTotal", m.get(r + "Resist", 0)) for r in RESISTS if r + "ResistTotal" in m] + [(1, "Life", 0.97 * m["Life"])]
        return out

    def unmet(self, stats, changes):
        """Equipment whose attribute requirement is not reached."""
        p, ignores = stats[0], self.ignores_requirements(changes)
        return {(a, s) for a in ATTRS for s in SLOTS
                if p.get(f"{a}RequirementsOn{s}", 0) > p[a] and not (ignores and a == "Str" and s == "Weapon 1")}

    def legal(self, stats, changes):
        return (stats is not None and (not stats[2] or self.base[2]) and not ff.breaks_build(stats, self.f.base)
                and self.unmet(stats, changes) <= self.unmet(self.base, {}))

    def score(self, stats, weights=None):
        return self.points(self.vector(stats), weights or self.weights)

    # -- vectors: damage, EHP, five maximum hits (all as logs), then the needs ----------------------

    def vector(self, stats):
        p = stats[0]
        logs = [log(max(p[k], 1e-3)) for k in ["FightDPS", "TotalEHP"] + [h + "MaximumHitTaken" for h in ff.HITS]]
        return logs + [stats[i].get(k, 0) for i, k, _ in self.needs]

    def points(self, v, w):
        z = self.zero
        return w[0] * (v[0] - z[0]) + w[1] * (v[1] - z[1]) + w[2] * (self.hit(v) - self.hit(z))

    def hit(self, v):
        return v[self.weak] if self.killer else min(v[2:7])

    # -- rares -----------------------------------------------------------------------------------

    def blanks(self, slot):
        types = {"Ring 1": ["Ring"], "Ring 2": ["Ring"], "Weapon 1": WEAPONS, "Weapon 2": OFFHANDS + WEAPONS}.get(slot, [slot])
        have = {a.lower(): self.base[0][a] for a in ATTRS}
        if self.ignores and slot == "Weapon 1":
            have["str"] = 1e9
        return ff.plain(self.lua.bases(slot, self.f.pob.table(types), self.f.pob.table(have))) or []

    def screen(self):
        """Per slot, the kinds of base worth looking at, with every affix measured: self.kinds[slot] = [cluster]."""
        blanks = [b for s in self.slots for b in self.blanks(s)]
        groups = {}
        for b, r in zip(blanks, self.measure([{b["slot"]: b["text"]} for b in blanks])):
            if r and (not r[2] or self.base[2]):
                b["v"], b["req"] = self.vector(r), self.base_needs(b["slot"], r[0])
                groups.setdefault(b["slot"], {}).setdefault(b["kind"], []).append(b)
        self.kinds, tries = {}, []
        for slot, kinds in groups.items():
            best = lambda w: sorted(kinds, key=lambda k: -max(self.points(b["v"], w) for b in kinds[k]))
            order = best(self.weights)[:CLUSTERS] + best((0.1, 0.2, 0.7))[:1]
            if self.worn[slot] and self.worn[slot]["kind"] in kinds:
                order.append(self.worn[slot]["kind"])
            self.kinds[slot] = []
            for k in dict.fromkeys(order):
                top = max(kinds[k], key=lambda b: self.points(b["v"], self.weights))
                c = {"slot": slot, "kind": k, "bases": kinds[k], "top": top, "affixes": ff.plain(self.lua.affixes(top["text"])) or []}
                self.kinds[slot].append(c)
                tries += [(c, a, a["tiers"][0]) for a in c["affixes"]]
        self.measure_affixes(tries)
        # Only affixes that do something get their lower tiers measured.
        more = []
        for c in (c for cs in self.kinds.values() for c in cs):
            c["affixes"] = [a for a in c["affixes"] if a["tiers"][0].get("d") and self.useful(a["tiers"][0]["d"])]
        self.kinds = {slot: [c for c in cs if self.hopeful(c)] for slot, cs in self.kinds.items()}
        for c in (c for cs in self.kinds.values() for c in cs):
            for a in c["affixes"]:
                n = len(a["tiers"])
                a["at"] = {name: a["tiers"][min(n - 1, self.as_good_as_worn(c["slot"], a, round(down * n / 8)))] for name, (_, down) in AMBITION.items()}
                more += [(c, a, t) for t in {t["id"]: t for t in a["at"].values()}.values() if "d" not in t]
        self.measure_affixes(more)
        self.half_sets = {}

    def base_needs(self, slot, p):
        """{position of an attribute in the vector: what the base itself asks for}"""
        return {7 + i: p.get(f"{k}RequirementsOn{slot}", 0) for i, (_, k, _) in enumerate(self.needs)
                if k in ATTRS and not (k == "Str" and slot == "Weapon 1" and self.ignores)}

    def as_good_as_worn(self, slot, a, tier):
        """Movement speed, attributes, Spirit and companion life are kept, not improved: ask for the tier worn now."""
        d, worn = a["tiers"][0]["d"], self.worn[slot]
        if not worn or d[0] > 5e-3 or not any(d[7 + i] > 1e-6 for i, n in enumerate(self.needs) if "Resist" not in n[1]):
            return tier
        have = {self.shape(l["line"]): l["line"] for l in worn["lines"]}
        old = have.get(self.shape(a["tiers"][0]["lines"][0]))
        number = lambda line: float(re.search(r"[\d.]+", line)[0])
        if not old or not re.search(r"\d", old):
            return tier
        return min(tier, next((i for i in range(len(a["tiers"]) - 1, -1, -1) if number(a["tiers"][i]["lines"][0]) >= number(old)), 0))

    def measure_affixes(self, tries):
        results = self.measure([{c["slot"]: self.text(c["top"], [t])} for c, _, t in tries])
        for (c, _, t), r in zip(tries, results):
            t["d"] = [x - y for x, y in zip(self.vector(r), c["top"]["v"])] if r else None

    def hopeful(self, c):
        """Could the best affixes at their best tiers beat the item worn now, with room for how they multiply?"""
        def most(w):
            gain = lambda side: sum(sorted((sum(x * y for x, y in zip(w, (a["tiers"][0]["d"][0], a["tiers"][0]["d"][1], a["tiers"][0]["d"][self.weak])))
                                            for a in c["affixes"] if a["type"] == side), reverse=True)[:3])
            return max(self.points(b["v"], w) for b in c["bases"]) + 1.3 * (gain("Prefix") + gain("Suffix"))
        return any(most(w) > 0 for w in self.objectives.values())

    def useful(self, d):
        return max(abs(x) for x in d[:7]) > 5e-4 or max(d[7:]) > 1e-6

    @staticmethod
    def text(blank, tiers):
        return "\n".join([blank["text"]] + [l for t in tiers for l in t["lines"]])

    def halves(self, cluster, ambition, weights, short):
        """Sets of up to three prefixes, and of suffixes, that score well or supply the needs in `short`."""
        key = (id(cluster), ambition, weights, short)
        if key in self.half_sets:
            return self.half_sets[key]
        value = lambda d: weights[0] * d[0] + weights[1] * d[1] + weights[2] * d[self.weak]
        out = []
        for side in ("Prefix", "Suffix"):
            mods = [(value(a["at"][ambition]["d"]), a, a["at"][ambition]["d"]) for a in cluster["affixes"]
                    if a["type"] == side and a["at"][ambition].get("d")]
            mods.sort(key=lambda m: -m[0])
            picked = [m for m in mods if m[0] > 1e-4][:8]
            for i in short:
                picked += [m for m in sorted(mods, key=lambda m: -m[2][i])[:3] if m[2][i] > 0 and m not in picked]
            sets = {}
            for n in range(4):
                for combo in combinations(picked, n):
                    if len({m[1]["group"] for m in combo}) == n:
                        total = [sum(x) for x in zip(*(m[2] for m in combo))] or [0.0] * len(self.zero)
                        entry = (sum(m[0] for m in combo), [m[1] for m in combo], total)
                        sets.setdefault((n, *sorted(m[1].get("genesis") or "" for m in combo)) + tuple(round(total[i], 2) for i in short), []).append(entry)
            out.append(sorted((e for es in sets.values() for e in sorted(es, key=lambda e: -e[0])[:3]), key=lambda e: -e[0]))
        self.half_sets[key] = out
        return out

    @staticmethod
    def obtainable(affixes, ambition):
        special = [a["genesis"] for a in affixes if a.get("genesis")]
        return len(special) <= GENESIS[ambition] and len(set(special)) <= 1

    def choose(self, cluster, blank, start, ambition, weights, count=5):
        """Best affix combinations by adding up measurements: [(estimate, blank, affixes)]. Real scores come later."""
        limit, least = AMBITION[ambition][0], {7 + i: n[2] for i, n in enumerate(self.needs)}
        for i, need in blank["req"].items():
            least[i] = max(least[i], need)
        short = tuple(i for i, need in least.items() if start[i] < need - 1e-6)
        prefixes, suffixes = self.halves(cluster, ambition, weights, short)
        fits = [(e + f, pre, suf, dp, ds) for e, pre, dp in prefixes for f, suf, ds in suffixes
                if len(pre) + len(suf) <= limit and self.obtainable(pre + suf, ambition)
                and all(start[i] + dp[i] + ds[i] >= least[i] - 1e-6 for i in short)]
        out = []
        for _, pre, suf, dp, ds in sorted(fits, key=lambda x: -x[0])[:4 * count]:
            v = [a + b + c for a, b, c in zip(start, dp, ds)]
            if all(v[i] >= need - 1e-6 for i, need in least.items()):
                out.append((self.points(v, weights), blank, pre + suf))
        return sorted(out, key=lambda x: -x[0])[:count]

    def options_for(self, slot, ambition, weights, other=None, count=5):
        """choose() over every base of a slot. other = what a change elsewhere adds to the vector."""
        out, worn = [], (self.worn[slot] or {}).get("base")
        for c in self.kinds.get(slot, []):
            for b in c["bases"]:
                start = [x + y for x, y in zip(b["v"], other)] if other else b["v"]
                out += [(e, b, affixes, c) for e, b, affixes in self.choose(c, b, start, ambition, weights, count)]
        return sorted(out, key=lambda x: (-round(x[0], 4), x[1]["base"] != worn))[:count]

    def item(self, blank, affixes, ambition):
        return self.text(blank, [a["at"][ambition] for a in affixes])

    def rares(self):
        """[plan] with the best legal item per slot, ambition and objective, refined by swapping single affixes."""
        tries = []
        for slot in self.slots:
            for ambition in AMBITION:
                for aim, w in self.objectives.items():
                    tries += [self.plan(slot, ambition, aim, b, a, c) for _, b, a, c in self.options_for(slot, ambition, w)]
        plans = self.best_of(tries)
        for _ in range(2):
            more = []
            for p in plans:
                if p["ambition"] == "modest" and p["aim"] != "best overall":
                    continue
                pool = sorted(p["cluster"]["affixes"], key=lambda a: -self.points([z + d for z, d in zip(self.zero, a["at"][p["ambition"]].get("d") or [-1.0] * len(self.zero))], p["w"]))[:10]
                for i, old in enumerate(p["affixes"]):
                    rest = p["affixes"][:i] + p["affixes"][i + 1:]
                    more += [{**p, "affixes": rest + [a]} for a in pool if a not in p["affixes"] and a["type"] == old["type"]
                             and a["group"] not in {x["group"] for x in rest}
                             and self.obtainable(rest + [a], p["ambition"])]
            better = self.best_of(plans + more)
            if [p["text"] for p in better] == [p["text"] for p in plans]:
                break
            plans = better
        return self.trim(plans)

    def best_of(self, tries):
        best = {}
        for p in tries:
            p["text"] = self.item(p["blank"], p["affixes"], p["ambition"])
        todo = [p for p in tries if "stats" not in p or p.get("measured") != p["text"]]
        for p, r in zip(todo, self.measure([{p["slot"]: p["text"]} for p in todo])):
            p["stats"], p["measured"] = r, p["text"]
        for p in tries:
            if self.legal(p["stats"], {p["slot"]: p["text"]}):
                p["points"], key = self.score(p["stats"], p["w"]), (p["slot"], p["ambition"], p["aim"])
                if p["points"] > 0 and (key not in best or p["points"] > best[key]["points"]):
                    best[key] = p
        return list(best.values())

    def trim(self, plans):
        """Work out what each affix is worth; drop those that do nothing."""
        jobs = [(p, a) for p in plans for a in p["affixes"]]
        results = self.measure([{p["slot"]: self.item(p["blank"], [x for x in p["affixes"] if x is not a], p["ambition"])} for p, a in jobs])
        for p in plans:
            p["worth"] = []
        for (p, a), r in zip(jobs, results):
            needed = not self.legal(r, {p["slot"]: ""})
            p["worth"].append((a, p["points"] - self.score(r, p["w"]) if r else 0, needed))
        for p in plans:
            idle = [a for a, w, needed in p["worth"] if w < 5e-4 and not needed]
            if idle:
                affixes = [a for a in p["affixes"] if a not in idle]
                text = self.item(p["blank"], affixes, p["ambition"])
                r = self.measure([{p["slot"]: text}])[0]
                if self.legal(r, {p["slot"]: text}):
                    p.update(affixes=affixes, text=text, stats=r, points=self.score(r, p["w"]), worth=[x for x in p["worth"] if x[0] in affixes])
        return plans

    # -- pairs: one item covers what the other gives up ----------------------------------------------

    def covered(self, firsts, plans, uniques, ambition, aim):
        """firsts: [(slot, text, info)]. Pair each with a rare elsewhere built to make the whole legal, and keep the pairs
        worth more than the best legal items for the two slots. Returns [(score, info, other plan, stats)]."""
        w, best = self.objectives[aim], {}
        for x in [p for p in plans if p["ambition"] == ambition] + [u for u in uniques if u["legal"]]:
            best[x["slot"]] = max(best.get(x["slot"], 0), self.score(x["stats"], w))
        tries = []
        for (slot, text, info), r in zip(firsts, self.measure([{s: t} for s, t, _ in firsts])):
            if not r or r[2] and not self.base[2]:
                continue
            gives = [a - b for a, b in zip(self.vector(r), self.zero)]
            for other in self.slots:
                if other != slot:
                    tries += [(slot, text, info, self.plan(other, ambition, aim, b, a, c)) for _, b, a, c in self.options_for(other, ambition, w, gives, 3)]
        out = []
        for (slot, text, info, plan), r in zip(tries, self.measure([{s: t, p["slot"]: p["text"]} for s, t, _, p in tries])):
            if self.legal(r, {slot: text, plan["slot"]: plan["text"]}) and self.score(r) >= ff.MIN_SCORE:
                gain = self.score(r, w)
                if gain > best.get(slot, 0) + best.get(plan["slot"], 0) + SYNERGY:
                    out.append((gain, info, plan, r))
        return sorted(out, key=lambda x: -x[0])

    def plan(self, slot, ambition, aim, blank, affixes, cluster):
        return {"slot": slot, "ambition": ambition, "aim": aim, "w": self.objectives[aim], "blank": blank, "affixes": affixes, "cluster": cluster,
                "text": self.item(blank, affixes, ambition)}

    def relaxed(self, ambition, aim):
        """The best items per slot when resistances and attributes do not matter."""
        needs, self.needs = self.needs, [(i, k, -1e9) for i, k, _ in self.needs]
        try:
            return [self.plan(slot, ambition, aim, b, a, c) for slot in self.slots
                    for _, b, a, c in self.options_for(slot, ambition, self.objectives[aim], count=1)]
        finally:
            self.needs = needs

    # -- uniques -----------------------------------------------------------------------------------

    def uniques(self):
        have = {(s, w["name"]) for s, w in self.worn.items() if w}
        names = {n for _, n in have}
        found = [u for s in self.slots for u in ff.plain(self.lua.uniques(s)) or [] if u["name"] not in names]
        for u, r in zip(found, self.measure([{u["slot"]: u["text"]} for u in found])):
            u["stats"] = r
        found = [u for u in found if u["stats"]]
        for u in found:
            v = self.vector(u["stats"])
            u["score"], u["legal"] = self.score(u["stats"]), self.legal(u["stats"], {u["slot"]: u["text"]})
            u["promise"] = sum(max(0.0, w * min(1.0, a - b)) for w, a, b in zip(self.weights, (v[0], v[1], self.hit(v)), (self.zero[0], self.zero[1], self.hit(self.zero))))
        return found

    @staticmethod
    def distinct(uniques, count, key=lambda u: -u["promise"]):
        out = {}
        for u in sorted(uniques, key=key):
            out.setdefault(u["name"], u)
        return list(out.values())[:count]

    def unique_pairs(self, uniques, plans):
        """Two items that do more together than apart."""
        chosen = [u for s in self.slots for u in self.distinct([u for u in uniques if u["slot"] == s and u["promise"] > 0.005], 3)]
        parts = [(u["slot"], u["text"], max(0.0, u["score"]) if u["legal"] else 0.0, u) for u in chosen]
        parts += [(p["slot"], p["text"], p["points"], p) for p in plans if p["ambition"] == "good" and p["aim"] == "best overall"]
        pairs = [(a, b) for a, b in combinations(parts, 2) if a[0] != b[0] and ("name" in a[3] or "name" in b[3])
                 and a[3].get("name", 1) != b[3].get("name", 2)]
        out = []
        for (a, b), r in zip(pairs, self.measure([{a[0]: a[1], b[0]: b[1]} for a, b in pairs])):
            if self.legal(r, {a[0]: a[1], b[0]: b[1]}) and self.score(r) > a[2] + b[2] + SYNERGY:
                out.append((self.score(r), a[3], b[3], r))
        return sorted(out, key=lambda x: -x[0])

    def other_changes(self):
        """Support swaps in each skill's least useful socket, and short passive paths paid for by the cheapest refund."""
        f, api, table = self.f, self.f.pob.api, ff.plain
        skills = table(api.supports()) or []
        alone = [Change("without support", "", (s["group"], g["index"])) for s in skills for g in s["current"] or []]
        worst = {}
        for c, r in zip(alone, f.try_all(alone)):
            if c.args[0] not in worst or self.f_score(r) > worst[c.args[0]][0]:
                worst[c.args[0]] = (self.f_score(r), c.args[1])
        swaps = [c for c in f.supports({(s["group"], o["id"]) for s in skills for o in s["options"] or []})
                 if not c.doubts and worst[c.args[0]][1] == c.args[1]]
        passives, seen = [], set()
        for c in f.passives([(0, a) for a in table(api.additions(2)) or []]):
            if not c.doubts and c.args[3] not in seen:
                seen.add(c.args[3]); passives.append(c)
        return swaps + passives

    def f_score(self, stats):
        return ff.score(stats, self.f.base, self.f.goal)

    def enablers(self, uniques):
        """Uniques that make another change much better than it is today."""
        changes = self.other_changes()
        alone = [self.f_score(r) for r in self.f.try_all(changes)]
        out = []
        steps = [Change(c.kind, "", c.args) for c in self.f.steps]
        # one more change will not rescue a unique that costs far more than any of them gives
        chosen = self.distinct([u for u in uniques if u["legal"] and u["score"] > -max(alone, default=0) - 0.05], 4)
        bare = [Change(c.kind, "", c.args) for c in changes]
        parts = [(u, i) for u in chosen for i in range(0, len(bare), 25)]
        if self.f.pool:
            jobs = [self.f.pool.submit(_with_items_job, steps, {u["slot"]: u["text"]}, bare[i:i + 25]) for u, i in parts]
            results = [j.result() for j in jobs]
        else:
            results = [_with_items(self.f, {u["slot"]: u["text"]}, bare[i:i + 25]) for u, i in parts]
        for (u, i), rs in zip(parts, results):
            for c, a, r in zip(changes[i:], alone[i:], rs):
                if self.legal(r, {u["slot"]: u["text"]}) and self.score(r) > max(0, u["score"]) + max(0, a) + SYNERGY:
                    out.append((self.score(r), u, c, r))
        return sorted(out, key=lambda x: -x[0])

    # -- telling the player ----------------------------------------------------------------------------

    def find_unmeasured(self, texts):
        """{text: [line]} the lines of each item whose loss changes no number PoB gives us, or that PoB cannot read."""
        jobs = [(slot, text, l) for slot, text in texts for l in ff.plain(self.lua.without_lines(text)) or []]
        whole = dict(zip([t for _, t in texts], self.measure([{s: t} for s, t in texts])))
        out = {t: [] for _, t in texts}
        for (slot, text, l), r in zip(jobs, self.measure([{s: l["text"]} for s, _, l in jobs])):
            full = whole[text]
            same = r and full and r[2] == full[2] and all(abs(r[i].get(k, 0) - v) <= 1e-6 * max(1, abs(v)) for i in (0, 1) for k, v in full[i].items() if not isinstance(v, bool))
            if l["unread"] and not l["line"].startswith("Bonded:") or same:
                out[text].append((l["line"], l["unread"]))
        return out

    @staticmethod
    def shape(line):
        return re.sub(r"Slots\b", "Slot", re.sub(r"\d[\d.]*", "#", line))

    def losses(self, slot, text):
        """Lines of the worn item the new one does not have, and doubts about losing them."""
        old = self.worn[slot]
        if not old:
            return [], []
        new = {self.shape(l["line"]) for l in ff.plain(self.lua.without_lines(text)) or []}
        lost = [l["line"] for l in old["lines"] if self.shape(l["line"]) not in new and not l["line"].startswith("Bonded:")]
        hidden = [l for l, _ in self.unmeasured.get(old["text"], []) if l in lost and not TRIVIAL.search(l)]
        doubts = [f"gives up \"{l}\" on your {old['name']}, which the numbers don't show" for l in hidden]
        doubts += [f"gives up the skill from your {old['name']}: {l[14:]}" for l in lost if l.startswith("Grants Skill") and l not in hidden]
        return lost, doubts

    def side_effects(self, stats, changes):
        p, q, out = stats[0], self.base[0], []
        for key, name, keep in (("ManaUnreserved", "available mana", 0.75), ("ManaRegenRecovery", "mana regeneration", 0.75),
                                ("LifeRegenRecovery", "life regeneration", 0.75), ("StunThreshold", "stun threshold", 0.7)):
            if q.get(key, 0) > 0 and p.get(key, 0) < keep * q[key]:
                out.append(f"{name} falls from {q[key]:.0f} to {p.get(key, 0):.0f}")
        for slot, text in changes.items():
            old, new = self.worn[slot], ff.plain(self.lua.describe(text))
            if old and slot.startswith("Weapon") and new["type"] != old["type"]:
                out.append(f"changes your {old['type']} for a {new['type']}: check that every skill you use still works with it")
        return out

    def rare_change(self, p):
        lost, doubts = self.losses(p["slot"], p["text"])
        tiers = [a["at"][p["ambition"]] for a in p["affixes"]]
        if any("taken from Mana before Life" in l for t in tiers for l in t["lines"]):
            doubts.append("part of the extra survivability only counts while you have mana left")
        return Change("item", f"{p['slot']}: {p['ambition']} rare {p['blank']['base']}", (p["slot"], p["text"]),
                      [l for t in tiers for l in t["lines"]], lost, doubts)

    def explain(self, parts, stats):
        """Copies of the rare plans in a combination, with what each affix is worth to the whole."""
        items = {x["slot"]: x["text"] for x in parts if isinstance(x, dict)}
        out = []
        for x in parts:
            if isinstance(x, dict) and "affixes" in x:
                rest = [{**items, x["slot"]: self.item(x["blank"], [b for b in x["affixes"] if b is not a], x["ambition"])} for a in x["affixes"]]
                x = {**x, "points": self.score(stats, x["w"]), "worth": [(a, self.score(stats, x["w"]) - self.score(r, x["w"]), not self.legal(r, s))
                                                                      for a, s, r in zip(x["affixes"], rest, self.measure(rest))]}
            out.append(x)
        return out

    def rare_how(self, p):
        worth = {id(a): (w, needed) for a, w, needed in p["worth"]}
        tiers = [(a, a["at"][p["ambition"]]) for a in p["affixes"]]
        level = max([t["level"] for _, t in tiers], default=1)
        out = [f"{p['slot']}: look for a rare {p['blank']['label']} (item level {level} or more to craft it) with:"]
        for a, t in sorted(tiers, key=lambda x: (not worth[id(x[0])][1], -worth[id(x[0])][0])):
            w, needed = worth[id(a)]
            note = " - needed: without it the build loses something it relies on" if needed else " - most of the gain" if w > 0.5 * p["points"] else " - optional" if w < 5e-4 else ""
            out.append(f"  {a['type'].lower()}: {t['range']}{note}")
        if any(a.get("genesis") for a in p["affixes"]):
            special = [a["at"][p["ambition"]]["range"] for a in p["affixes"] if a.get("genesis")]
            out.append(f"  Only Breach's Genesis Tree gives this item {' and '.join(special)}, so few are for sale")
        return out + self.finish(p["slot"], p["text"])

    def finish(self, slot, text):
        """What still has to be done to a bought item."""
        info, out = ff.plain(self.lua.describe(text)), []
        runes = [r for r in info["runes"] if r != "None"]
        if runes:
            out.append(f"Socket: {', '.join(runes)} (as on the item you wear now)")
        if info["quality"] and slot not in ("Amulet", "Ring 1", "Ring 2", "Belt"):
            out.append(f"Raise quality to {info['quality']}%")
        out += [f"Anoint again: {l}" for l in info["anoints"]]
        return out

    def rare_link(self, p):
        category = self.lua.category(p["slot"], p["text"])
        must, wanted = [], []
        needed = {id(a) for a, _, n in p["worth"] if n}
        for a, w, _ in p["worth"]:
            if w < 5e-4 and id(a) not in needed:
                continue
            for s in a["at"][p["ambition"]]["stats"]:
                filt = trade_links.stat_filter(s["hash"], s["low"])
                if filt and filt["id"] in self.stats_known:
                    (must if id(a) in needed else wanted).append(filt)
        return trade_links.rare(category, must, wanted, self.league)

    def unique_change(self, u):
        lost, doubts = self.losses(u["slot"], u["text"])
        title = u["name"] + (f" ({u['variant']})" if u.get("variant") else "")
        lines = [l["line"] for l in ff.plain(self.lua.without_lines(u["text"])) or [] if not l["line"].startswith("Bonded:")]
        for line, unread in self.unmeasured.get(u["text"], []):
            if unread:
                doubts.append(f"PoB cannot read \"{line}\"")
            elif DOWNSIDE.search(line) and not TRIVIAL.search(line):
                doubts.append(f"\"{line}\" may hurt in a way the numbers don't show")
        if u.get("several"):
            doubts.append("this unique comes in several versions; the one shown is PoB's default, so compare before buying")
        return Change("item", f"{u['slot']}: {title}", (u["slot"], u["text"]), lines, lost, doubts)

    def part(self, x):
        """(change, how, links) for a unique, a rare plan or any other Change."""
        if isinstance(x, Change):
            return x, [x.title], []
        if "affixes" in x:
            return self.rare_change(x), self.rare_how(x), [self.rare_link(x)]
        how = [x["name"], f"Buy {x['name']} ({x['base']}{', ' + x['variant'] if x.get('variant') else ''}) for {x['slot']}; numbers assume middle rolls"]
        return self.unique_change(x), how + self.finish(x["slot"], x["text"]), [self.exact.link(x["text"])]

    def proposal(self, parts, stats, title=None, note=None):
        done = [self.part(x) for x in parts]
        # a unique's exact name stays on the first line
        done_order = sorted(range(len(parts)), key=lambda i: not (isinstance(parts[i], dict) and "name" in parts[i]))
        changes = [d[0] for d in done]
        doubts = self.side_effects(stats, {c.args[0]: c.args[1] for c in changes if c.kind == "item"})
        how = [l for i in done_order for l in done[i][1]] + ([note] if note else [])
        return Proposal(NAME, title or " + ".join(c.title for c in changes), changes, Cost(likely=None, basis="price unknown"),
                        how, [l for d in done for l in d[2]], doubts)

    def run(self):
        self.screen()
        plans = self.rares()
        uniques = self.uniques() if self.options.get("uniques", True) else []
        singles = self.distinct([u for u in uniques if u["legal"] and u["score"] > ff.MIN_SCORE], UNIQUES_KEPT, lambda u: -u["score"])
        found = []  # (score, parts, stats, note)
        if self.options.get("pairs", True):
            rares, covered = [], []
            for aim, w in self.objectives.items():
                # worth covering: uniques that would help if only they were legal
                lacking = self.distinct([u for u in uniques if not u["legal"] and not u["stats"][2] and self.score(u["stats"], w) > 0.01], 8,
                                        lambda u: -self.score(u["stats"], w))
                covered += self.covered([(u["slot"], u["text"], u) for u in lacking], plans, uniques, "good", aim)
                for ambition in ("good", "excellent"):
                    rares += self.covered([(p["slot"], p["text"], p) for p in self.relaxed(ambition, aim)], plans, uniques, ambition, aim)
            rares.sort(key=lambda x: -self.score(x[3])); covered.sort(key=lambda x: -self.score(x[3]))
            together = self.unique_pairs(uniques, plans)
            for group, note in ((rares, "Buy both: each covers something the other gives up."), (covered, "Buy both: the rare covers what the unique lacks."),
                                (together, "These two are worth more together than apart.")):
                seen = {}
                for s, a, b, r in group:
                    # one line per pair of slots / per unique
                    key = tuple(x.get("name") for x in (a, b) if "name" in x) or tuple(sorted((a["slot"], b["slot"]))) + (a["ambition"], a["aim"])
                    if key not in seen and len(seen) < PAIRS_KEPT:
                        seen[key] = 1
                        found.append((s, self.explain([a, b], r), r, note))
        if self.options.get("enablers", True):
            seen = {}
            for s, u, c, r in self.enablers(uniques):
                if seen.get(u["name"], 0) < 1 and len(seen) < PAIRS_KEPT:
                    seen[u["name"]] = 1
                    found.append((s, [u, c], r, f"{u['name']} makes this change much better than it is on your build today."))
        used = {u["text"]: u for u in singles + [x for _, parts, _, _ in found for x in parts if isinstance(x, dict) and "name" in x]}
        self.unmeasured = self.find_unmeasured([(s, w["text"]) for s, w in self.worn.items() if w and s in self.slots] + [(u["slot"], u["text"]) for u in used.values()])
        out, texts = [], set()
        for p in sorted(plans, key=lambda p: p["aim"] != "best overall"):
            key = (p["slot"], p["blank"]["base"], frozenset(p["text"].splitlines()))
            if key not in texts:
                texts.add(key)
                aim = " for your weakest hit" if p["aim"] != "best overall" else ""
                out.append(self.proposal([p], p["stats"], f"{p['slot']}: {p['ambition']} rare {p['blank']['base']}{aim}"))
        out += [self.proposal([u], u["stats"]) for u in singles]
        out += [self.proposal(parts, r, note=note) for _, parts, r, note in found]
        return [p for p in self.f.judge(out) if p.score >= ff.MIN_SCORE]


def propose(finder, options=None):
    return Gear(finder, options or {}).run()
