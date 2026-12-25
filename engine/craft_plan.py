"""Planning one craft: what a plain base costs to turn into the wanted item, and what is worth buying half-made."""
import itertools, re
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

from . import crafting
from .planner import FRACTURED, JUNK, LOW, PLAIN, PLAIN_BASE, Planner, TooLarge
from .trade_links import STATUS, url
from .weights import alloys, weights

WORLDS = 3       # sets of odds a craft is calculated with
LARGE = 5        # from this many modifiers on each set takes about a minute, so only the best one is used
SCRATCH = 5.0    # a half-made base that saves less than this many Exalted Orbs is not worth looking for


def every(base):
    return base.mods["Item"] + base.mods["Desecrated"] + base.mods["Bloodmarked"] + [m for _, m in base.emotions if m.source == "Alloy"]


def families(base):
    out = {}
    for m in every(base):
        if m.level <= base.item.level: out.setdefault((m.side, m.group), []).append(m)
    return out


def bases(planner):
    """States worth looking for on the trade site: some wanted modifiers already there, clean or with useless ones."""
    out, n = [], len(planner.wants)
    for size in range(1, n):
        for some in itertools.combinations(range(n), size):
            sides = [sum(planner.side(i) == s for i in some) for s in (0, 1)]
            if max(sides) > planner.limit: continue
            free = [planner.limit - x for x in sides]
            if size <= 2 and max(sides) <= 1: out.append(planner.state("MAGIC", [(i, PLAIN) for i in some]))
            for junk in {(0, 0), (min(1, free[0]), min(1, free[1])), tuple(free)}:
                have = [(i, PLAIN) for i in some]
                out.append(planner.state("RARE", have, junk))
                for k in range(size):
                    out.append(planner.state("RARE", have[:k] + [(some[k], FRACTURED)] + have[k + 1:], junk))
    return [s for s in dict.fromkeys(out) if not planner.done(s)]


def link(planner, state, league, finished=False):
    """The search for a state; `finished` ones need no item level, as nothing is crafted on them any more."""
    filters = []
    for code, flag in state[1]:
        if code >= LOW: continue
        mod = planner.wants[code].lowest
        for hash_, line in mod.hashes:
            low = re.search(r"\(?(-?\d+(?:\.\d+)?)", line)
            kind = "fractured" if flag == FRACTURED else "explicit"
            filters.append({"id": f"{kind}.stat_{hash_}"} | ({"value": {"min": float(low[1])}} if low else {}))
    kinds = {"rarity": {"option": state[0].lower()}} | ({} if finished else {"ilvl": {"min": planner.level}})
    query = {"status": {"option": STATUS}, "type": planner.info["base"], "stats": [{"type": "and", "filters": filters}],
             "filters": {"type_filters": {"filters": kinds},
                         "misc_filters": {"filters": {"corrupted": {"option": "false"}}}}}
    return url(query, league)


def run(job):
    base, wants, need, prices, plain, only, odds, start, paid, first = job
    if odds.pop("plain_reveals", False): crafting.EXCLUSIVE = {0: 1.0}
    p = Planner(base, wants, need, prices, base_price=plain, only=only, **odds)
    mine = p.state("RARE", *start) if start else None
    slots = [s for i in range(len(wants)) for full in (False, True) if (s := p.almost(i, full))] if first else []
    plan = p.solve(slots + (bases(p) if first and len(wants) < 5 else []) + ([mine] if mine else []), (mine, paid) if mine and paid is not None else None)
    return p, plan, mine


def whittled(job, cost):
    """The same with Omen of Whittling, or None if it does not help. Worth a look only when a craft costs several omens."""
    base, wants, need, prices, plain, only, odds, start, paid, _ = job
    omen = prices.price("Omen of Whittling")
    if len(wants) > 4 or not omen or cost < 3 * omen or (only and "Omen of Whittling" not in only): return None
    p = Planner(base, wants, need, prices, base_price=plain, only=only, whittle=True, **{k: v for k, v in odds.items() if k != "plain_reveals"})
    if not p.split: return None
    mine = p.state("RARE", *start) if start else None
    try: plan = p.solve([mine] if mine else [], (mine, paid) if mine and paid is not None else None)
    except TooLarge: return None
    return (p, plan, mine) if plan.values[mine or plan.start] < cost * .98 else None

@dataclass
class Craft:
    base: object            # craft_data.Worn
    wants: list
    planner: Planner        # these three are for the first set of odds
    plan: object
    start: tuple            # the state it starts from
    said: object            # planner whose describe() knows the states below
    average: float          # Exalted Orbs, without the first base
    low: float              # ...and under the other sets of odds
    high: float
    costs: list             # sorted, one per simulated success
    used: dict              # {material: how many}
    visits: list            # [(state, action, times)]
    known: float            # share of the modifiers with listed odds, None without any
    odds: str
    market: object

    @property
    def fresh(self): return self.plan.values.get(self.planner.state(), 0)

    def chance_cost(self, share): return self.costs[min(len(self.costs) - 1, int(len(self.costs) * share))] if len(self.costs) >= 200 else None

    def offers(self, most=6):
        """[(most worth paying, what it still costs after that, first step, state)] for half-made items to look for, best first."""
        p, v, out, shown = self.planner, self.plan.values, [], set()
        for worth, s in sorted(((self.fresh + p.base_price - v[s], s) for s in bases(p) if s in v), key=lambda x: -x[0]):
            key = frozenset(x for x in s[1] if x[0] < JUNK)
            if key in shown or worth < SCRATCH: continue
            shown.add(key)
            out.append((worth, v[s], self.plan.policy[s][0], s))
            if len(out) >= most: break
        return out


def craft(base, wants, need, prices, plain=PLAIN_BASE, only=None, start=None, paid=None, plain_reveals=False):
    """A Craft. start: (have, junk) of a half-made base as Planner.state takes them, paid its price. Raises ValueError with a reason."""
    listed, known = weights(base.info, base.mods["Item"] + base.mods["Desecrated"])
    models = [("PoE2DB's community estimates", dict(weights=listed))] if listed else []
    models += [("every tier equally likely", dict(model="equal")), ("high tiers rarer", dict(model="rare tops"))]
    if plain_reveals:
        crafting.EXCLUSIVE = {0: 1.0}  # here, and in the processes that do the work
        for _, how in models: how["plain_reveals"] = True
    if len(wants) >= LARGE: models = models[:1]
    jobs = [(base, wants, need, prices, plain, only, m[1], start, paid, m is models[0]) for m in models]
    with ProcessPoolExecutor(WORLDS) as pool: results = list(pool.map(run, jobs))
    p, plan, mine = results[0]
    better = whittled(jobs[0], plan.values[mine or plan.start])
    others = [r[1].values[r[2] or r[1].start] for r in results]
    said, follow, at = better or (p, plan, mine)
    at = at or follow.start
    if better: others[0] = follow.values[at]
    costs, used, visits = said.play(follow, at)
    return Craft(base, wants, p, plan, at, said, follow.values[at], min(others), max(others), costs, used, visits,
                 known if listed else None, models[0][0], prices)


def with_alloys(base):
    base.emotions += alloys(base.info)
    return base
