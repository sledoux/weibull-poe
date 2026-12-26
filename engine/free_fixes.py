"""Find improvements that need no new gear: passive respecs, support gems, runes and quality.

Greedy: apply the best change, recalculate, look again. Each gain is therefore measured on top of the
changes before it, and the reported total comes from PoB, not from adding percentages.

Damage is a boss fight, sustained or just the opener, with every companion counted; see engine/fight.lua.

PoB does not measure everything (area, presence, immunities, "two companions"...). A change that gives up
something unmeasured is never applied; the best of those are returned separately as trade-offs to judge.
"""
import os, re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from math import log

from .changes import KINDS, Change, register
from .optimizers import load_all
from .pob import Pob

GOALS = {"offense": (0.70, 0.15, 0.15), "balanced": (0.40, 0.30, 0.30), "defense": (0.10, 0.45, 0.45)}
HITS = ["Physical", "Fire", "Cold", "Lightning", "Chaos"]
# What usually kills the player moves survival between the two ways it is measured: (share of effective HP, of the biggest hit).
DEATHS = {"": (0.5, 0.5), "one": (0.15, 0.85), "many": (0.85, 0.15)}
SLOTS = ["Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots"]
MAX_POINTS = 5     # longest passive path / largest refund considered
SHORTLIST = 25     # candidates per kind re-tested after each applied change
MIN_SCORE = 0.004  # ignore changes smaller than about 0.4%
SUPPORTS_KEPT = 25 # supports per skill that get tried in every socket
PARRY_EVERY = 8.0  # seconds between parries on a boss; None = opener: one parry, then burst
WORKERS = int(os.environ.get("WEIBULL_WORKERS") or max(1, min(10, (os.cpu_count() or 2) // 2)))
# Support descriptions that promise something the damage and life numbers leave out.
LOSES = re.compile(r"take and deal less|take less|leech|area of effect|splash|portion of hit damage|recoup", re.I)
RISKS = re.compile(r"take more damage|deal and take more|take and deal less|deal less|sacrific|destroy|lose life", re.I)
NEEDED = re.compile(r"FightDPS|AllyLife|TotalEHP|MaximumHitTaken$|Resist$|^(Req)?(Str|Dex|Int)$|SpiritUnreserved|EffectiveMovementSpeedMod|^Life$|OffhandDropped")


def summary(stats):
    player = stats[0]
    hits = {h: player[h + "MaximumHitTaken"] for h in HITS}
    return {"dps": player["FightDPS"], "ehp": player["TotalEHP"],
            "weakest": min(hits, key=hits.get), "weakest_hit": min(hits.values()), "hits": hits}


def aim(goal, death="", damage=""):
    """A goal that also says what kills the player: death is a key of DEATHS, damage one of HITS or "" for whatever is weakest."""
    return "/".join((goal, death, damage)) if death or damage else goal


def weights(goal):
    """((damage, effective HP, biggest hit), damage type that hit is of or "")"""
    name, death, damage = (goal.split("/") + ["", ""])[:3]
    offence, *rest = GOALS[name]
    return (offence, *(sum(rest) * share for share in DEATHS[death])), damage


def score(new, old, goal):
    """Weighted log gain, so +10% then +10% scores the same as +21% at once."""
    a, b, (w, damage) = summary(new), summary(old), weights(goal)
    if damage: a["weakest_hit"], b["weakest_hit"] = a["hits"][damage], b["hits"][damage]
    ratio = lambda k: log(max(a[k], 1e-9) / b[k]) if b[k] > 0 else 0.0
    return w[0] * ratio("dps") + w[1] * ratio("ehp") + w[2] * ratio("weakest_hit")


def problems(new, old):
    """What gets worse in a way the score does not show: resistances, attributes, minion life, Spirit, movement speed."""
    p, q, out = new[0], old[0], []
    for r in ("Fire", "Cold", "Lightning", "Chaos"):
        if p[r + "Resist"] < q[r + "Resist"] - 1e-6:
            out.append(f"{r} Resistance drops from {q[r + 'Resist']:.0f}% to {p[r + 'Resist']:.0f}%")
    for a in ("Str", "Dex", "Int"):  # PoB leaves a requirement out when nothing has it
        before, after = max(0, q.get("Req" + a, 0) - q[a]), max(0, p.get("Req" + a, 0) - p[a])
        if after > before + 1e-6:
            out.append(f"{after:.0f} {a} short of what your gear and gems need")
    m, n = new[1], old[1]
    if n.get("Life") and (m.get("Life", 0) < 0.97 * n["Life"]
                          or any(m.get(r + "Resist", 0) < n.get(r + "Resist", 0) - 1e-6 for r in ("Fire", "Cold", "Lightning", "Chaos"))):
        out.append("your companion or minion gets weaker")
    elif any(k.startswith("AllyLife") and p.get(k, 0) < 0.97 * q.get(k, 0) for k in q.keys() | p.keys()):
        out.append("a companion loses life")
    if p["SpiritUnreserved"] < min(0, q["SpiritUnreserved"]):
        out.append(f"{-p['SpiritUnreserved']:.0f} Spirit short")
    if p["EffectiveMovementSpeedMod"] < q["EffectiveMovementSpeedMod"] - 1e-6:
        out.append(f"movement speed drops {100 * (q['EffectiveMovementSpeedMod'] - p['EffectiveMovementSpeedMod']):.0f} points")
    return out


def breaks_build(new, old):
    return bool(problems(new, old))


def plain(value):
    """Lua table -> Python lists/dicts."""
    if not hasattr(value, "items"):
        return value
    d = {k: plain(v) for k, v in value.items()}
    return [d[i] for i in range(1, len(d) + 1)] if all(i in d for i in range(1, len(d) + 1)) else d


class Finder:
    def __init__(self, xml, goal="balanced", parry_every=PARRY_EVERY, pool=None):
        self.pob, self.goal, self.pool, self.steps = Pob(), goal, pool, []
        self.pob.load(xml)
        self.pob.api.start_fight(self.pob.table({"parryEvery": parry_every} if parry_every else {}))
        self.base = self.pob.equip()

    def stats(self, lua_result):
        return dict(lua_result[0]), dict(lua_result[1])

    def try_change(self, c):
        api, t = self.pob.api, self.pob.table
        if c.kind == "bundle":
            return self.together(c.args[0])
        if c.kind in KINDS:
            return KINDS[c.kind][0](self, *c.args)
        if c.kind == "item":  # (slot, item text)
            return self.pob.equip({c.args[0]: c.args[1]})
        if c.kind == "passive":
            remove, add, mode, _ = c.args
            return self.stats(api.try_passives(t(list(remove)), t(list(add)), mode))
        if c.kind == "support":
            return self.stats(api.try_support(*c.args))
        if c.kind == "without support":
            return self.stats(api.without_support(*c.args))
        if c.kind == "without node":
            return self.stats(api.without_node(*c.args))
        return self.pob.equip({c.args[0]: self.edited(c)})

    def try_all(self, changes):
        """Stats after each change on its own, spread over the worker processes when there are any."""
        if not self.pool or len(changes) < 2 * WORKERS:
            return [self.try_change(c) for c in changes]
        size = max(1, min(20, len(changes) // (3 * WORKERS)))
        bare = [Change(c.kind, "", c.args) for c in changes]
        steps = [Change(c.kind, "", c.args) for c in self.steps]
        jobs = [self.pool.submit(_work, steps, bare[i:i + size]) for i in range(0, len(bare), size)]
        return [stats for j in jobs for stats in j.result()]

    def edited(self, c):
        slot, socket, value = c.args
        if c.kind == "quality":
            return self.pob.api.edited_item(slot, None, value)
        runes = plain(self.pob.api.item_info(slot))["runes"]
        runes[socket] = value
        return self.pob.api.edited_item(slot, self.pob.table(runes), None)

    def apply_change(self, c):
        """Apply for real. False if PoB finds the resulting tree illegal (nothing is changed then)."""
        api = self.pob.api
        if c.kind in KINDS:
            if KINDS[c.kind][1](self, *c.args) is False:
                return False
        elif c.kind == "item":
            api.apply_item(*c.args)
        elif c.kind == "passive":
            remove, _, mode, target = c.args
            if not api.apply_passives(self.pob.table(list(remove)), target, mode):
                return False
        elif c.kind == "support":
            api.apply_support(*c.args)
        else:
            api.apply_item(c.args[0], self.edited(c))
        self.steps.append(c)
        return True

    def judge(self, proposals):
        """Fill in each proposal's combined effect on the current build; drop illegal or useless ones. Best first."""
        kept = []
        whole = [p.changes[0] if len(p.changes) == 1 else Change("bundle", "", (tuple(p.changes),)) for p in proposals]
        for p, new in zip(proposals, self.try_all(whole)):
            if new is None or breaks_build(new, self.base):
                continue
            p.score, p.before, p.after = score(new, self.base, self.goal), summary(self.base), summary(new)
            p.doubts = list(dict.fromkeys(p.doubts + [d for c in p.changes for d in c.doubts]))
            if p.score > 0:
                kept.append(p)
        return sorted(kept, key=lambda p: -p.score)

    def together(self, changes):
        """Stats with several changes applied at once, or None if they cannot be; the build is put back after."""
        saved, steps = self.pob.api.save(), len(self.steps)
        try:
            return self.pob.equip() if all(self.apply_change(c) for c in changes) else None
        finally:
            self.pob.api.restore(saved)
            del self.steps[steps:]

    def rate(self, changes):
        """Score each change; keep the legal ones that help, best first."""
        kept = []
        for c, new in zip(changes, self.try_all(changes)):
            c.score = score(new, self.base, self.goal)
            if c.score > 0 and not breaks_build(new, self.base):
                kept.append(c)
        return sorted(kept, key=lambda c: -c.score)

    def measured(self, stats):
        """Does losing this visibly change damage or survivability?"""
        a, b = summary(stats), summary(self.base)
        return any(abs(a[k] - b[k]) > 1e-6 * max(1, abs(b[k])) for k in ("dps", "ehp", "weakest_hit"))

    def node_doubts(self, nodes):
        """{node id: why refunding it is a judgement call, or None}"""
        nodes = list({n["id"]: n for n in nodes}.values())
        results = self.try_all([Change("without node", "", (n["id"],)) for n in nodes])
        return {n["id"]: f"PoB doesn't measure what {n['name']} gives you"
                if n["unread"] or (not n["attribute"] and not self.measured(r)) else None for n, r in zip(nodes, results)}

    # -- candidates of each kind --

    def supports(self, wanted=None):
        """Swaps for every skill that counts; `wanted` limits them to those (skill, support) pairs."""
        skills = plain(self.pob.api.supports())
        alone = [Change("without support", "", (s["group"], g["index"])) for s in skills for g in s["current"] or []]
        without = dict(zip((c.args for c in alone), self.try_all(alone)))
        if wanted is None:
            # Rank supports in each skill's least useful socket first; only the best get tried everywhere.
            trials = []
            for s in skills:
                if s["current"]:
                    worst = max(s["current"], key=lambda g: score(without[s["group"], g["index"]], self.base, self.goal))
                    trials += [Change("support", "", (s["group"], worst["index"], o["id"])) for o in s["options"] or []]
            wanted, count = set(), {}
            for score_, c in sorted(((score(r, self.base, self.goal), c) for c, r in zip(trials, self.try_all(trials))), key=lambda x: -x[0]):
                group = c.args[0]
                if count.get(group, 0) < SUPPORTS_KEPT:
                    count[group] = count.get(group, 0) + 1
                    wanted.add((group, c.args[2]))
        out = []
        for s in skills:
            current = s["current"] or []
            for old in current:
                doubts = []
                if not self.measured(without[s["group"], old["index"]]) or LOSES.search(old.get("description") or ""):
                    doubts.append(f"PoB's numbers miss part of what {old['name']} does: {old.get('description')}")
                others = [g for g in current if g is not old]
                taken = {f for g in others for f in g["families"]} | {g["name"] for g in others}
                for new in s["options"] or []:
                    if (s["group"], new["id"]) not in wanted or new["name"] == old["name"] or new["name"] in taken or taken & set(new["families"]):
                        continue
                    text = new.get("description") or ""
                    risk = [f"{new['name']} has a downside the numbers miss"] if RISKS.search(text) else []
                    out.append(Change("support", f"{s['skill']}: swap {old['name']} for {new['name']}",
                                      (s["group"], old["index"], new["id"]), [text], doubts=doubts + risk))
        return out

    def items(self):
        info = {s: plain(self.pob.api.item_info(s)) for s in SLOTS}
        info = {s: i for s, i in info.items() if i and i["editable"]}
        used = [r for i in info.values() for r in i["runes"]]
        out = []
        for slot, i in info.items():
            if i["quality"] < i["maxQuality"]:
                out.append(Change("quality", f"{slot}: raise quality from {i['quality']}% to {i['maxQuality']}%",
                                  (slot, None, i["maxQuality"])))
            lines = {o["name"]: o["lines"] for o in i["options"]}
            for n, old in enumerate(i["runes"]):
                if old in i["runes"][:n]:
                    continue  # identical sockets give identical results
                for o in i["options"]:
                    if o["name"] == old or (o.get("limit") and used.count(o["name"]) >= o["limit"]):
                        continue
                    title = f"{slot}: " + (f"fill empty socket with {o['name']}" if old == "None" else f"replace {old} with {o['name']}")
                    out.append(Change("rune", title, (slot, n, o["name"]), o["lines"], lines.get(old, [])))
        return out

    def additions(self):
        """(gain, addition) for every reachable path, ignoring what must be refunded to pay for it."""
        paths = plain(self.pob.api.additions(MAX_POINTS))
        changes = [Change("passive", "", ((), tuple(n["id"] for n in a["nodes"]), a["mode"], a["id"])) for a in paths]
        out = [(score(new, self.base, self.goal), a) for a, new in zip(paths, self.try_all(changes))]
        return sorted((x for x in out if x[0] > MIN_SCORE), key=lambda x: -x[0] / len(x[1]["nodes"]))

    def passives(self, additions):
        """Pair each promising path with the least useful points that can pay for it."""
        found = plain(self.pob.api.removals(MAX_POINTS))
        results = self.try_all([Change("passive", "", ((r["id"],), (), r["mode"], 0)) for r in found])
        refunds = [(-score(new, self.base, self.goal), r) for r, new in zip(found, results)]
        doubtful = self.node_doubts([n for r in found for n in r["nodes"]])
        out = []
        for _, a in additions:
            need = len(a["nodes"])
            usable = [(loss, r) for loss, r in refunds
                      if r["mode"] == a["mode"] and a["root"] not in {n["id"] for n in r["nodes"]}]
            clear = [x for x in usable if not any(doubtful[n["id"]] for n in x[1]["nodes"])]
            plans = []
            for pool in (clear, usable):  # fully measured refunds first, then anything
                plans += [[r] for _, r in sorted((x for x in pool if len(x[1]["nodes"]) >= need), key=lambda x: x[0])[:2]]
                pick, seen = [], set()
                for _, r in sorted(pool, key=lambda x: x[0] / len(x[1]["nodes"])):
                    ids = {n["id"] for n in r["nodes"]}
                    if len(seen) < need and not ids & seen:
                        pick.append(r); seen |= ids
                if len(seen) >= need and len(pick) > 1:
                    plans.append(pick)
            for plan in plans:
                removed = [n for r in plan for n in r["nodes"]]
                kind = "weapon-set points" if a["mode"] else "points"
                doubts = [d for d in dict.fromkeys(doubtful[n["id"]] for n in removed) if d]
                gains = [l for n in a["nodes"] for l in n["lines"]]
                if any("haven't been hit" in l.lower() for l in gains):
                    doubts.append("the gain only applies while you haven't been hit recently")
                named = lambda ns: ", ".join(dict.fromkeys(n["name"] for n in ns))
                out.append(Change("passive",
                                  f"Passives: refund {len(removed)} {kind} ({named(removed)}), take {need} ({named(a['nodes'])})",
                                  (tuple(r["id"] for r in plan), tuple(n["id"] for n in a["nodes"]), a["mode"], a["id"]),
                                  gains, [l for n in removed for l in n["lines"]], doubts))
        return out


def _try_worn(finder, slot, raw):
    """Like equipping an item, but None when it cannot go there. Losing the off-hand to it is reported."""
    try:
        player, minion, dropped = finder.pob.equip({slot: raw})
    except Exception:
        return None
    if dropped: player["OffhandDropped"] = 1
    return player, minion


register("worn", _try_worn, lambda finder, slot, raw: finder.pob.api.apply_item(slot, raw))


_worker = None


def _start(xml, goal, parry_every):
    global _worker
    load_all()
    _worker = Finder(xml, goal, parry_every)
    _worker.untouched = _worker.pob.api.save()


def workers(xml, goal="balanced", parry_every=PARRY_EVERY):
    """Process pool for Finder(..., pool=...); use it in a with block."""
    return ProcessPoolExecutor(WORKERS, initializer=_start, initargs=(xml, goal, parry_every))


def _work(steps, changes):
    """In a worker: bring the build to exactly the main process's steps, then try each change."""
    done = [(c.kind, c.args) for c in _worker.steps]
    if done != [(c.kind, c.args) for c in steps[:len(done)]]:  # the main process went back and took another way
        _worker.pob.api.restore(_worker.untouched)
        _worker.steps.clear()
    for c in steps[len(_worker.steps):]:
        _worker.apply_change(c)
    slim = lambda d: {k: v for k, v in d.items() if NEEDED.search(k)}
    results = [_worker.try_change(c) for c in changes]
    return [r and tuple(slim(d) for d in r[:2]) for r in results]


@dataclass
class Report:
    before: tuple        # stats before any change
    after: tuple         # stats with every step applied
    steps: list          # Changes, in the order applied
    tradeoffs: list      # Changes on top of the steps that need the player's judgement (not applied)
    fight: dict          # what the damage number includes, before any change
    fight_after: dict    # the same with every step applied
    uncounted: list      # effects the build mentions that are left out, and what each would add


def find(xml, goal="balanced", max_steps=8, max_tradeoffs=4, parry_every=PARRY_EVERY):
    with workers(xml, goal, parry_every) as pool:
        f = Finder(xml, goal, parry_every, pool)
        start, fight = f.base, plain(f.pob.api.fight_details())
        uncounted = plain(f.pob.api.fight_uncounted()) or []
        additions = f.additions()
        promising = {a["id"] for _, a in additions[:SHORTLIST]} | {a["id"] for _, a in sorted(additions, key=lambda x: -x[0])[:SHORTLIST]}
        good_supports = {(c.args[0], c.args[2]) for c in f.rate(f.supports())[:SHORTLIST]}
        good_items = {c.args for c in f.rate(f.items())[:SHORTLIST]}
        while True:
            # Rebuild candidates from the current state, keeping only those the full scan found promising.
            again = [(0, a) for a in plain(f.pob.api.additions(MAX_POINTS)) if a["id"] in promising]
            options = [c for c in f.rate(f.passives(again) + f.supports(good_supports)
                                         + [c for c in f.items() if c.args in good_items]) if c.score >= MIN_SCORE]
            done = len(f.steps) >= max_steps
            chosen = None if done else next((c for c in options if not c.doubts and f.apply_change(c)), None)
            if not chosen:
                break
            new = f.pob.equip()
            chosen.before, chosen.after, chosen.score = summary(f.base), summary(new), score(new, f.base, goal)
            f.base = new
        tradeoffs, seen = [], set()
        for c in options:
            key = c.args[3] if c.kind == "passive" else c.title
            if c.doubts and key not in seen and len(tradeoffs) < max_tradeoffs:
                seen.add(key)
                c.before, c.after = summary(f.base), summary(f.try_change(c))
                tradeoffs.append(c)
        return Report(start, f.base, f.steps, tradeoffs, fight, plain(f.pob.api.fight_details()), uncounted)
