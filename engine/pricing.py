"""Prices proposals from what they tell the player to buy. Anything without a listed price stays unknown."""
import re

from .changes import Cost

GEM = re.compile(r"Uncut (?:Skill|Spirit|Support) Gem \(Level \d+\)")
TIER = re.compile(r"\(tier (\d) support\)")
LINEAGE = re.compile(r'Lineage Support "([^"]+)"')
ORB = re.compile(r"(?:Lesser|Greater|Perfect) Jeweller's Orb")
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


def fill_in(proposals, market):
    for p in proposals:
        if p.cost.likely is not None: continue
        found = None
        if p.source == "gear" and len(p.changes) == 1 and p.how and market.unique_price(p.how[0]) is not None:
            price = market.unique_price(p.how[0])  # cheapest copy; good rolls cost more
            found = Cost(price, price, price, f"cheapest listed, {market.basis()}")
        else:
            prices = [(market.price(n), count) for n, count in shopping(p) or [(None, 1)] if n]
            if prices and all(x is not None for x, _ in prices):
                total = sum(x * count for x, count in prices)
                found = Cost(total, total, total, market.basis())
        if found: p.cost = found
