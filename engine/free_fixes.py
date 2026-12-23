"""Find improvements that need no new gear: passive respecs, support gems, runes and quality.

Greedy: apply the best change, recalculate, look again. Each gain is therefore measured on top of the
changes before it, and the reported total comes from PoB, not from adding percentages.

PoB does not measure everything (area, presence, immunities, "two companions"...). A change that gives up
something unmeasured is never applied; the best of those are returned separately as trade-offs to judge.
"""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from math import log

from .pob import Pob

GOALS = {"offense": (0.70, 0.15, 0.15), "balanced": (0.40, 0.30, 0.30), "defense": (0.10, 0.45, 0.45)}
HITS = ["Physical", "Fire", "Cold", "Lightning", "Chaos"]
SLOTS = ["Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots"]
MAX_POINTS = 5     # longest passive path / largest refund considered
SHORTLIST = 40     # candidates per kind re-tested after each applied change
MIN_SCORE = 0.004  # ignore changes smaller than about 0.4%


def summary(stats):
    player, minion = stats[0], stats[1]
    hits = {h: player[h + "MaximumHitTaken"] for h in HITS}
    return {"dps": player.get("CombinedDPS", 0) + minion.get("CombinedDPS", 0), "ehp": player["TotalEHP"],
            "weakest": min(hits, key=hits.get), "weakest_hit": min(hits.values()), "hits": hits}


def score(new, old, goal):
    """Weighted log gain, so +10% then +10% scores the same as +21% at once."""
    a, b, w = summary(new), summary(old), GOALS[goal]
    ratio = lambda k: log(max(a[k], 1e-9) / b[k]) if b[k] > 0 else 0.0
    return w[0] * ratio("dps") + w[1] * ratio("ehp") + w[2] * ratio("weakest_hit")


def breaks_build(new, old):
    """True if resistances, attributes, Spirit or movement speed get worse in a way that matters."""
    p, q = new[0], old[0]
    if any(p[r + "Resist"] < q[r + "Resist"] - 1e-6 for r in ("Fire", "Cold", "Lightning", "Chaos")):
        return True
    for a in ("Str", "Dex", "Int"):
        before, after = max(0, q["Req" + a] - q[a]), max(0, p["Req" + a] - p[a])
        if after > before + 1e-6:
            return True
    m, n = new[1], old[1]
    if n.get("Life") and (m.get("Life", 0) < 0.97 * n["Life"]
                          or any(m.get(r + "Resist", 0) < n.get(r + "Resist", 0) - 1e-6 for r in ("Fire", "Cold", "Lightning", "Chaos"))):
        return True  # companion/minion durability
    return (p["SpiritUnreserved"] < min(0, q["SpiritUnreserved"])
            or p["EffectiveMovementSpeedMod"] < q["EffectiveMovementSpeedMod"] - 1e-6)


@dataclass
class Change:
    kind: str                 # passive | support | rune | quality
    title: str
    args: tuple               # what try_change/apply_change need
    gains: list = field(default_factory=list)   # stat lines added
    losses: list = field(default_factory=list)  # stat lines given up
    doubts: list = field(default_factory=list)  # why PoB's numbers do not tell the whole story
    score: float = 0.0
    before: dict = None
    after: dict = None


def plain(value):
    """Lua table -> Python lists/dicts."""
    if not hasattr(value, "items"):
        return value
    d = {k: plain(v) for k, v in value.items()}
    return [d[i] for i in range(1, len(d) + 1)] if all(i in d for i in range(1, len(d) + 1)) else d


class Finder:
    def __init__(self, xml, goal="balanced"):
        self.pob, self.goal = Pob(), goal
        self.pob.load(xml)
        self.assumptions = []
        if self.pob.api.assume_companion_rage():
            self.assumptions.append("your companion is at maximum Rage (PoB had it at 0)")
        self.base = self.pob.equip()

    def stats(self, lua_result):
        return dict(lua_result[0]), dict(lua_result[1])

    def try_change(self, c):
        api, t = self.pob.api, self.pob.table
        if c.kind == "passive":
            remove, add, mode, _ = c.args
            return self.stats(api.try_passives(t(list(remove)), t(list(add)), mode))
        if c.kind == "support":
            return self.stats(api.try_support(*c.args))
        return self.pob.equip({c.args[0]: self.edited(c)})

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
        if c.kind == "passive":
            remove, _, mode, target = c.args
            return bool(api.apply_passives(self.pob.table(list(remove)), target, mode))
        if c.kind == "support":
            api.apply_support(*c.args)
        else:
            api.apply_item(c.args[0], self.edited(c))
        return True

    def rate(self, changes):
        """Score each change; keep the legal ones that help, best first."""
        kept = []
        for c in changes:
            new = self.try_change(c)
            c.score = score(new, self.base, self.goal)
            if c.score > 0 and not breaks_build(new, self.base):
                kept.append(c)
        return sorted(kept, key=lambda c: -c.score)

    def measured(self, stats):
        """Does losing this visibly change damage or survivability?"""
        a, b = summary(stats), summary(self.base)
        return any(abs(a[k] - b[k]) > 1e-6 * max(1, abs(b[k])) for k in ("dps", "ehp", "weakest_hit"))

    def node_doubt(self, node, cache):
        if node["id"] not in cache:
            unseen = node["unread"] or (not node["attribute"] and not self.measured(self.stats(self.pob.api.without_node(node["id"]))))
            cache[node["id"]] = f"PoB doesn't measure what {node['name']} gives you" if unseen else None
        return cache[node["id"]]

    # -- candidates of each kind --

    def supports(self):
        info = plain(self.pob.api.supports())
        current, out = info["current"], []
        for old in current:
            doubts = [] if self.measured(self.stats(self.pob.api.without_support(old["index"]))) else \
                [f"PoB doesn't measure what {old['name']} does here"]
            others = [g for g in current if g is not old]
            taken = {f for g in others for f in g["families"]} | {g["name"] for g in others}
            for new in info["options"] or []:
                if new["name"] != old["name"] and new["name"] not in taken and not taken & set(new["families"]):
                    out.append(Change("support", f"{info['skill']}: swap {old['name']} for {new['name']}",
                                      (old["index"], new["id"]), [new.get("description") or ""], doubts=doubts))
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
        out = []
        for a in plain(self.pob.api.additions(MAX_POINTS)):
            ids = [n["id"] for n in a["nodes"]]
            new = self.stats(self.pob.api.try_passives(self.pob.table([]), self.pob.table(ids), a["mode"]))
            gain = score(new, self.base, self.goal)
            if gain > MIN_SCORE:
                out.append((gain, a))
        return sorted(out, key=lambda x: -x[0] / len(x[1]["nodes"]))

    def passives(self, additions):
        """Pair each promising path with the least useful points that can pay for it."""
        refunds, cache = [], {}
        for r in plain(self.pob.api.removals(MAX_POINTS)):
            new = self.stats(self.pob.api.try_passives(self.pob.table([r["id"]]), self.pob.table([]), r["mode"]))
            refunds.append((-score(new, self.base, self.goal), r))
        out = []
        for _, a in additions:
            need = len(a["nodes"])
            usable = [(loss, r) for loss, r in refunds
                      if r["mode"] == a["mode"] and a["root"] not in {n["id"] for n in r["nodes"]}]
            clear = [x for x in usable if not any(self.node_doubt(n, cache) for n in x[1]["nodes"])]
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
                doubts = [d for d in dict.fromkeys(self.node_doubt(n, cache) for n in removed) if d]
                gains = [l for n in a["nodes"] for l in n["lines"]]
                if any("haven't been hit" in l.lower() for l in gains):
                    doubts.append("the gain only applies while you haven't been hit recently")
                named = lambda ns: ", ".join(dict.fromkeys(n["name"] for n in ns))
                out.append(Change("passive",
                                  f"Passives: refund {len(removed)} {kind} ({named(removed)}), take {need} ({named(a['nodes'])})",
                                  (tuple(r["id"] for r in plan), tuple(n["id"] for n in a["nodes"]), a["mode"], a["id"]),
                                  gains, [l for n in removed for l in n["lines"]], doubts))
        return out


def _scan(job):
    """Full scan of one kind of change, in its own process."""
    kind, xml, goal = job
    f = Finder(xml, goal)
    return f.additions() if kind == "additions" else f.rate(getattr(f, kind)())


@dataclass
class Report:
    before: tuple        # stats before any change
    after: tuple         # stats with every step applied
    steps: list          # Changes, in the order applied
    tradeoffs: list      # Changes on top of the steps that need the player's judgement (not applied)
    assumptions: list


def find(xml, goal="balanced", max_steps=8, max_tradeoffs=4):
    kinds = ["additions", "supports", "items"]
    with ProcessPoolExecutor(3) as pool:
        jobs = [pool.submit(_scan, (k, xml, goal)) for k in kinds]
        f = Finder(xml, goal)
        additions, supports, items = [j.result() for j in jobs]
    start, steps = f.base, []
    promising = {a["id"] for _, a in additions[:SHORTLIST]} | {a["id"] for _, a in sorted(additions, key=lambda x: -x[0])[:SHORTLIST]}
    wanted = {k: {c.args[1:] if k == "supports" else c.args for c in v[:SHORTLIST]} for k, v in (("supports", supports), ("items", items))}
    while True:
        # Rebuild candidates from the current state, keeping only those the full scan found promising.
        again = [(0, a) for a in plain(f.pob.api.additions(MAX_POINTS)) if a["id"] in promising]
        options = [c for c in f.rate(f.passives(again)
                                     + [c for c in f.supports() if c.args[1:] in wanted["supports"]]
                                     + [c for c in f.items() if c.args in wanted["items"]]) if c.score >= MIN_SCORE]
        done = len(steps) >= max_steps
        chosen = None if done else next((c for c in options if not c.doubts and f.apply_change(c)), None)
        if not chosen:
            break
        new = f.pob.equip()
        chosen.before, chosen.after, chosen.score = summary(f.base), summary(new), score(new, f.base, goal)
        f.base = new
        steps.append(chosen)
    tradeoffs, seen = [], set()
    for c in options:
        key = c.args[3] if c.kind == "passive" else c.title
        if c.doubts and key not in seen and len(tradeoffs) < max_tradeoffs:
            seen.add(key)
            c.before, c.after = summary(f.base), summary(f.try_change(c))
            tradeoffs.append(c)
    return Report(start, f.base, steps, tradeoffs, f.assumptions)
