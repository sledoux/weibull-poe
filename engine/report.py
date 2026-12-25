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


def effect(after, before):
    """Percent change of each number, or None when there was nothing to compare with."""
    out = {k: 100 * (after[k] / before[k] - 1) if before[k] else None for k in ("dps", "ehp", "weakest_hit")}
    return out | {"weakest": after["weakest"]}


def what(family):
    return "companions" if family == "Companion" else family


def build(b):
    main = {k: b.stats[k] for k in ("dps", "ehp", "weakest", "weakest_hit")}
    low = [k[:-6] for k in ("FireResist", "ColdResist", "LightningResist") if b.more[k] < 75]
    return {"name": b.name, "label": b.label, "skill": b.skill, "family": what(b.family), "switched": b.switched, **main,
            "more": [[NAMES.get(k, k), 100 * b.more[k] if k == "EffectiveMovementSpeedMod" else b.more[k]] for k in SHOWN], "low": low}


def lookup(key, name, link, seen):
    """One thing whose price the player can look up, with what they saw last."""
    e = seen.entry(key)
    return {"key": key, "name": name, "link": link, "seen": e and
            {"text": "none for sale" if e["amount"] is None else f"{e['amount']:g} {e['unit']}", "old": e["old"],
             "on": time.strftime("%d %b", time.localtime(e["at"]))}}


def proposal(p, rate, seen=None, worth=None):
    cost, seen = p.cost, seen or Seen()
    searches = [lookup(k, label(l), l, seen) for k, l in zip(keys(p), p.links)] or \
        ([lookup(keys(p)[0], p.title, None, seen)] if cost.likely is None or cost.basis == "the price you saw" else [])
    price = money(cost.likely, rate)
    if price and cost.high > cost.low: price += f" ({money(cost.low, rate)} to {money(cost.high, rate)})"
    return {"title": p.title, "source": p.source, "price": price, "basis": cost.basis if cost.likely else None,
            "chance": None if p.chance >= 0.995 else 100 * p.chance, "effect": effect(p.after, p.before),
            "how": p.how, "searches": searches, "doubts": p.doubts, "worth": worth and money(worth, rate),
            "extra": money(cost.low, rate) if cost.likely is None and cost.low else None}


def advice(a, rate, seen=None):
    def plan(p):
        return {"budget": p.budget / rate, "spent": money(p.spent, rate), "left": max(0, p.budget - p.spent) / rate, "steps": [proposal(s, rate, seen) for s in p.steps],
                "effect": effect(p.after, p.before)}
    return {"plans": [plan(p) for p in a.plans], "check": [proposal(p, rate, seen, worth) for p, worth in a.check], "fresh": FRESH,
            "your_call": [proposal(p, rate, seen) for p in a.your_call[:6]], "failed": sorted(a.failed), "basis": a.market.basis(),
            "rate": rate}


def comparison(c, rate, goal=None, top=6, seen=None):
    seen = seen or Seen()
    group = c.alike or c.others
    number = {id(b): i for i, b in enumerate(c.others, 1)}
    shared = []
    for title, of in (("Notable passives", lambda b: b.notables()), ("Unique items", lambda b: b.uniques()),
                        ("Skills", lambda b: b.gems()), (f"Supports for {what(c.mine.family)}", lambda b: b.supports(c.mine.skill))):
        if found := common(c.mine, group, of): shared.append({"title": title, "things": found[:15]})
    ideas = [{"title": i.change.title, "kind": i.kind, "price": money(i.price, rate), "effect": effect(i.after, c.mine.stats),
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
