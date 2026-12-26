"""Turns results into plain dicts for the page (engine/page.html), with prices in the words a player uses."""
import time

from .compare import ENOUGH, SHOWN, common
from .prices import FRESH, Seen, key, keys
from .trade_links import label

NAMES = {"EnergyShield": "Energy Shield", "EffectiveBlockChance": "Block %", "FireResist": "Fire res", "ColdResist": "Cold res",
         "LightningResist": "Lightning res", "ChaosResist": "Chaos res", "EffectiveMovementSpeedMod": "Move speed", "SpiritUnreserved": "Free Spirit"}
ADVICE = {"offense": "Your damage lags further behind than your survival: work on damage first.",
          "defense": "Your survival lags further behind than your damage: work on defences first.",
          "balanced": "Your damage and survival are in step with each other: improve both."}


def money(ex, rate):
    if ex is None: return None
    if not ex: return "free"
    return f"{ex / rate:.2g} div" if rate and ex >= rate else f"{ex:.2g} ex" if ex < 10 else f"{ex:.0f} ex"


def effect(after, before, damage=""):
    """Percent change of each number, or None when there was nothing to compare with. damage: a type of hit the player asked about."""
    out = {k: 100 * (after[k] / before[k] - 1) if before[k] else None for k in ("dps", "ehp", "weakest_hit")}
    if damage and damage != before["weakest"]: out["killer"] = [damage, 100 * (after["hits"][damage] / before["hits"][damage] - 1)]
    return out | {"weakest": after["weakest"]}


def what(family):
    return "companions" if family == "Companion" else family


def build(b):
    main = {k: b.stats[k] for k in ("dps", "ehp", "weakest", "weakest_hit")}
    low = [k[:-6] for k in ("FireResist", "ColdResist", "LightningResist") if b.more[k] < 75]
    free, seen = max(0, b.more.get("SpiritUnreserved", 0)), {}
    for m in b.about.get("minions", []): seen.setdefault(m["name"], {"name": m["name"], "count": m["count"], "more": int(free / m["each"] + 1e-6)})
    return {"minions": list(seen.values()), "name": b.name, "label": b.label, "skill": b.skill, "family": what(b.family), "switched": b.switched, **main,
            "more": [[NAMES.get(k, k), 100 * b.more[k] if k == "EffectiveMovementSpeedMod" else b.more[k]] for k in SHOWN], "low": low}


def lookup(key, name, link, seen):
    """One thing whose price the player can look up, with what they saw last."""
    e = seen.entry(key)
    return {"key": key, "name": name, "link": link, "seen": e and
            {"text": "none for sale" if e["amount"] is None else f"{e['amount']:g} {e['unit']}", "old": e["old"],
             "on": time.strftime("%d %b", time.localtime(e["at"]))}}


def proposal(p, rate, seen=None, worth=None, damage=""):
    cost, seen = p.cost, seen or Seen()
    searches = [lookup(k, label(l), l, seen) for k, l in zip(keys(p), p.links)] or \
        ([lookup(keys(p)[0], p.title, None, seen)] if cost.likely is None or cost.basis == "the price you saw" else [])
    price = money(cost.likely, rate)
    if price and cost.high > cost.low: price += f" ({money(cost.low, rate)} to {money(cost.high, rate)})"
    return {"title": p.title, "source": p.source, "price": price, "basis": cost.basis if cost.likely else None,
            "chance": None if p.chance >= 0.995 else 100 * p.chance, "effect": effect(p.after, p.before, damage),
            "how": p.how, "searches": searches, "doubts": p.doubts, "worth": worth and money(worth, rate),
            "extra": money(cost.low, rate) if cost.likely is None and cost.low else None}


def advice(a, rate, seen=None, damage=""):
    def plan(p):
        return {"budget": p.budget / rate, "spent": money(p.spent, rate), "left": max(0, p.budget - p.spent) / rate, "steps": [proposal(s, rate, seen, damage=damage) for s in p.steps],
                "effect": effect(p.after, p.before, damage)}
    return {"plans": [plan(p) for p in a.plans], "check": [proposal(p, rate, seen, worth, damage) for p, worth in a.check], "fresh": FRESH,
            "your_call": [proposal(p, rate, seen, damage=damage) for p in a.your_call[:6]], "failed": sorted(a.failed), "basis": a.market.basis(),
            "rate": rate}


def comparison(c, rate, goal=None, top=6, seen=None, damage=""):
    seen = seen or Seen()
    group = c.alike or c.others
    number = {id(b): i for i, b in enumerate(c.others, 1)}
    shared = []
    for title, of in (("Notable passives", lambda b: b.notables()), ("Unique items", lambda b: b.uniques()),
                        ("Skills", lambda b: b.gems()), (f"Supports for {what(c.mine.family)}", lambda b: b.supports(c.mine.skill))):
        if found := common(c.mine, group, of): shared.append({"title": title, "things": found[:15]})
    ideas = [{"title": i.change.title, "kind": i.kind, "price": money(i.price, rate), "effect": effect(i.after, c.mine.stats, damage),
              "versions": i.versions, "searches": [lookup(key(i.link), label(i.link), i.link, seen)] if i.link else [],
              "users": sorted({number[id(b)] for b in i.users}), "gains": i.change.gains[:8], "issues": i.issues,
              "doubts": i.change.doubts} for i in c.ideas]
    ready = lambda i: not i["issues"] and not i["doubts"]
    pick = lambda want: [i for kind in ("item", "passive", "support")
                         for i in [i for i in ideas if i["kind"] == kind and ready(i) == want][:top]]
    ticked = lambda b: sorted(set(b.about["ticked"]) - set(c.mine.about["ticked"]))[:8]
    return {"mine": build(c.mine), "others": [build(b) | {"alike": b in c.alike, "ticked": ticked(b)} for b in c.others],
            "failed": [b.name for b in c.failed], "offence": c.offence and 100 * c.offence, "defence": c.defence and 100 * c.defence,
            "advice": ADVICE[c.goal] if c.alike else None, "few": len(c.alike) < 3, "goal": goal or c.goal,
            "group": len(group), "enough": 100 * ENOUGH, "shared": shared, "ready": pick(True), "fix": pick(False)}


# -- the workbench (engine/workshop.py) ----------------------------------------------------------

STEPS = 14  # cases of a craft worth reading; the rest hardly ever come up


def trial(t, damage=""):
    """One item in one place."""
    return {"slot": t["slot"], "effect": effect(t["after"], t["before"], damage), "after": {k: t["after"][k] for k in ("dps", "ehp", "weakest", "weakest_hit")},
            "steps": t["steps"], "as_is": t["as_is"] and effect(t["as_is"], t["before"], damage), "problems": t["problems"], "better": t["score"] > 0}


def test(found, damage=""):
    return {"places": [trial(t, damage) for t in found["places"]], "unread": found["unread"]}


def modifiers(found, damage=""):
    speed = lambda m: "increased Movement Speed" in m["text"] and not m["special"]  # the numbers do not show what it is worth
    first = lambda m: speed(m) or m["spirit"]
    keep = ("id", "side", "text", "tiers", "unread", "special", "spirit")
    return {k: found[k] for k in ("slot", "named", "base", "level", "bases", "limit")} | {
        "modifiers": [{k: m[k] for k in keep} | {"useful": m["score"] > 0.002 or bool(first(m)), "speed": speed(m), "effect": effect(m["after"], found["before"], damage)} for m in sorted(found["modifiers"], key=lambda m: (not speed(m), not m["spirit"]))]}


def crafting(c, item, finished, rate, link, seen=None, damage="", patch=None):
    """A craft_plan.Craft, with the finished item tried on the build and the search for one."""
    seen, tell = seen or Seen(), lambda ex: money(ex, rate)
    listed = f"PoE2DB's community estimates cover {100 * c.known:.0f}% of the modifiers on this base." if c.known is not None else \
        "Nobody has estimated the odds for this base, so every modifier is taken to be equally likely."
    return {"base": c.base.info["base"], "level": c.base.item.level, "goal": [{"text": w.name, "side": w.side, "must": w.must} for w in c.wants],
            "need": c.planner.need, "patch": patch, "average": tell(c.average), "half": tell(c.chance_cost(.5)), "bad": tell(c.chance_cost(.9)),
            "low": tell(c.low), "high": tell(c.high), "spread": c.high > 1.05 * c.low, "settled": c.planner.converged,
            "plain": tell(c.planner.base_price), "one": len(c.wants) > 4, "odds": listed,
            "steps": [{"state": c.said.describe(s), "do": act, "times": n} for s, act, n in sorted(c.visits, key=lambda v: -v[2])[:STEPS] if n >= 0.05],
            "materials": [[name, n] for name, n in sorted(c.used.items(), key=lambda kv: -kv[1]) if n >= 0.05],
            "halfway": [{"worth": tell(worth), "rest": tell(rest), "first": first, "what": c.planner.describe(s), "link": link(c.planner, s, c.market.league)}
                        for worth, rest, first, s in c.offers(4)],
            "finished": lookup(key(finished), f"finished {label(finished)[2:]}", finished, seen), "item": item and trial(item, damage)}
