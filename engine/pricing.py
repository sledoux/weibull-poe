"""Prices proposals from what they tell the player to buy. Anything without a listed price stays unknown."""
import re

from . import trade_links
from .changes import Cost
from .prices import NONE, Seen, keys

GEM = re.compile(r"Uncut (?:Skill|Spirit|Support) Gem \(Level \d+\)")
TIER = re.compile(r"\(tier (\d) support\)")
LINEAGE = re.compile(r'Lineage Support "([^"]+)"')
ORB = re.compile(r"(?:Lesser|Greater|Perfect) Jeweller's Orb")
JEWELS = {"Diamond", "Ruby", "Emerald", "Sapphire"}  # unique ones are often only sold corrupted
BEST_SUPPORT = "Uncut Support Gem (Level 5)"  # when the tier is not known: the dearest it can be


def shopping(proposal):
    """[(name, count)] to buy, or None if part of it has no fixed market price (rare items, beasts, random jewels)."""
    items = []
    for c in proposal.changes:
        if c.kind == "rune":
            items.append((c.args[2], 1))
        elif c.kind == "support":
            items.append((BEST_SUPPORT, 1))
        elif c.kind == "skills":
            if any(e[0] == "beast" for e in c.args[0]): return None
            for line in proposal.how:
                if "Gemcutter's Prism" in line: return None  # how many it takes is not known here
                items += [(n, 1) for n in LINEAGE.findall(line) + ORB.findall(line)[:1]]
                if line.startswith("Get "):
                    tier = TIER.search(line)
                    items.append((f"Uncut Support Gem (Level {tier[1]})" if tier else BEST_SUPPORT, 1))
                else:
                    items += [(n, 1) for n in GEM.findall(line)[:1]]
        else:
            return None
    return items or None


def listed(link, market, versions):
    """poe.ninja's price for the unique a link searches for. It has one price per name, so none for uniques in versions."""
    q = trade_links.decode(link)
    if "name" not in q or q["name"] in versions: return None
    return market.unique_price(q["name"], corrupted=q.get("type") in JEWELS)


def fill_in(proposals, market, seen=None, versions=()):
    """Costs from the player's own prices first, then the market. Returns the proposals that can be bought at all."""
    seen, kept = seen or Seen(), []
    for p in proposals:
        own = [seen.price(k, market) for k in keys(p)]
        if NONE in own: continue
        kept.append(p)
        if not p.links:
            if own[0] is not None: p.cost = Cost(own[0], own[0], own[0], "the price you saw")
        elif p.cost.likely is None:
            each = [x if x is not None else listed(l, market, versions) for x, l in zip(own, p.links)]
            if None not in each:
                total = p.cost.low + sum(each)  # low = what is known already, such as finishing a bought item
                p.cost = Cost(total, total, total, "the price you saw" if None not in own else f"cheapest listed, {market.basis()}")
        if p.cost.likely is not None: continue
        found = None
        if not p.links:
            prices = [(market.price(n), count) for n, count in shopping(p) or [(None, 1)] if n]
            if prices and all(x is not None for x, _ in prices):
                total = sum(x * count for x, count in prices)
                found = Cost(total, total, total, market.basis())
        if found: p.cost = found
    return kept
