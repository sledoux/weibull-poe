"""Compares what every specialist proposes and picks the best plan for a budget.

Each pick is judged again on top of the picks before it, so overlapping upgrades are not counted twice. Proposals
with doubts, a poor chance or no known price are never picked; they are returned separately. The wishlist is the
best combination if the unpriced ones (mostly rare items) turn out affordable.
"""
import time
from dataclasses import dataclass, field

from .changes import Cost, Proposal
from .free_fixes import MIN_SCORE, PARRY_EVERY, Finder, summary, workers
from .market import market
from .optimizers import load_all
from .pricing import fill_in

STEPS = 12
ABOUT = {"runes": "runes and item quality", "tree and jewels": "passives and jewels", "gear": "gear and uniques",
         "skills": "skills and support gems", "crafting": "what you could craft"}
SURE = 0.8  # gambles below this chance are the player's call


@dataclass
class Plan:
    budget: float                               # Exalted Orbs
    steps: list = field(default_factory=list)   # Proposals in order, each measured on top of the ones before
    spent: float = 0.0
    before: dict = None
    after: dict = None
    score: float = 0.0


@dataclass
class Advice:
    plans: list      # one Plan per budget, smallest first
    best: dict       # source -> its best Proposals on the build as it is now
    wishlist: Plan   # best combination at the largest budget if everything unpriced were affordable
    market: object   # prices used
    unpriced: list   # would help, but nobody knows the price
    your_call: list  # would help, but gives something up that the numbers miss
    seconds: dict    # source -> time taken
    failed: dict     # source -> error text


def places(proposal):
    """What a proposal occupies. Two that share a place are alternatives: paying for both wastes one."""
    out = set()
    for c in proposal.changes:
        if c.kind in ("item", "rune", "quality"):
            socket = c.args[1] if c.kind == "rune" else c.kind
            out.add(("slot", c.args[0]) if c.kind == "item" else ("slot", c.args[0], socket))
        elif c.kind == "skills":  # edits: see optimizers/skills.py
            for edit in c.args[0]:
                out.add(("gem", edit[1]) if edit[0] == "supports" else tuple(map(str, edit[:2])))
        elif c.kind == "support":
            out.add(("gem", c.args[0], c.args[1]))
        elif c.kind == "tree":  # its points are re-checked against the real tree, its jewels fill sockets
            out |= {("slot", f"Jewel {socket}") for socket, _ in c.args[2]}
        elif c.kind != "passive":  # passives are re-checked against the real tree instead
            out.add((c.kind, *map(str, c.args[:2])))
    return out


def clash(a, b):
    """Shared place, or one replaces the whole item the other works on."""
    return any(x[:n] == y[:n] for x in a for y in b for n in (min(len(x), len(y)),))


def runes(finder, options):
    """Rune swaps and item quality; the specialists cover the rest."""
    return [Proposal("runes", c.title, [c], Cost(likely=None, basis="price unknown"), [c.title])
            for c in finder.rate(finder.items()) if c.score >= MIN_SCORE]


def spend(p):
    return p.cost.likely or 0.0


def reach(finder, pool, budget, value):
    """One greedy pass; value(proposal) decides what is picked next."""
    plan, taken, left = Plan(budget, before=summary(finder.base)), set(), list(pool)
    saved, start, first = finder.pob.api.save(), finder.base, len(finder.steps)
    try:
        while len(plan.steps) < STEPS:
            left = [p for p in left if spend(p) <= budget - plan.spent and not clash(places(p), taken)]
            left = [p for p in finder.judge([again(p) for p in left]) if p.score * p.chance >= MIN_SCORE]
            for p in sorted(left, key=value, reverse=True):
                undo, done = finder.pob.api.save(), len(finder.steps)
                if all(finder.apply_change(c) for c in p.changes):
                    break
                finder.pob.api.restore(undo)
                del finder.steps[done:]
            else:
                break
            finder.base = finder.pob.equip()
            left = [q for q in left if q is not p]
            taken |= places(p)
            plan.steps.append(p)
            plan.spent += spend(p)
            plan.score += p.score * p.chance
        plan.after = summary(finder.base)
        return plan
    finally:
        finder.pob.api.restore(saved)
        del finder.steps[first:]
        finder.base = start


def again(p):
    """A copy to judge afresh, so one plan's numbers do not overwrite another's."""
    return Proposal(p.source, p.title, p.changes, p.cost, p.how, p.links, list(p.doubts), p.chance)


def sure(p):
    return not p.doubts and p.chance >= SURE


def choose(finder, proposals, budgets):
    """Best plan for each budget: the better of 'biggest gain first' and 'most gain per orb first'."""
    ready = [p for p in proposals if sure(p) and p.cost.likely is not None]
    plans = []
    for budget in sorted(budgets):
        cheap = max(budget / 100, 1e-9)  # so free and nearly free upgrades are not infinitely attractive
        tries = [reach(finder, ready, budget, v) for v in
                 (lambda p: p.score * p.chance, lambda p: p.score * p.chance / (p.cost.likely + cheap))]
        # Everything affordable with less money is affordable now too.
        best = max(tries + [p for p in plans[-1:]], key=lambda p: p.score)
        plans.append(Plan(budget, best.steps, best.spent, best.before, best.after, best.score))
    return plans


def advise(xml, budgets, goal="balanced", options=None, parry_every=PARRY_EVERY, keep=5, tell=lambda text: None):
    """tell(text) is called as the work moves on, for showing progress."""
    options, seconds, failed, everything = dict(options or {}), {}, {}, []
    prices = options.setdefault("market", market())
    options.setdefault("league", prices.league or "Standard")
    with workers(xml, goal, parry_every) as pool:
        finder = Finder(xml, goal, parry_every, pool)
        specialists = [("runes", runes)] + [(m.NAME, m.propose) for m in load_all()]
        for name, propose in specialists:
            tell(f"Looking at {ABOUT.get(name, name)}")
            t = time.perf_counter()
            try:
                everything += propose(finder, options)
            except Exception as e:  # one broken specialist must not cost the player the rest
                failed[name] = f"{type(e).__name__}: {e}"
            seconds[name] = time.perf_counter() - t
            check = finder.pob.equip()[0]["FightDPS"]
            if abs(check - finder.base[0]["FightDPS"]) > 1e-6 * max(1, check):
                raise RuntimeError(f"{name} changed the build")
        tell("Choosing what is worth your money")
        fill_in(everything, prices)
        price = options.get("prices") or {}
        for p in everything:
            if p.cost.likely is None and p.title in price:
                p.cost.low = p.cost.likely = p.cost.high = price[p.title]
                p.cost.basis = "your price"
        judged = finder.judge(everything)
        plans = choose(finder, judged, budgets)
        wishlist = reach(finder, [p for p in judged if sure(p)], max(budgets), lambda p: p.score)
    best = {name: [p for p in judged if p.source == name][:keep] for name, _ in specialists}
    return Advice(plans, best, wishlist, prices, [p for p in judged if p.cost.likely is None and sure(p)],
                  [p for p in judged if not sure(p)], seconds, failed)
