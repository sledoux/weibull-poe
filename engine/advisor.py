"""Compares what every specialist proposes and picks the best plan for a budget.

Each pick is judged again on top of the picks before it, so overlapping upgrades are not counted twice. Proposals
with doubts, a poor chance or no known price are never picked; they are returned separately. For what has no known
price, the player gets the few searches that could change the plan, each with the most it is worth paying.
"""
import time
from itertools import combinations
from dataclasses import dataclass, field

from .changes import Cost, Proposal
from .free_fixes import MIN_SCORE, PARRY_EVERY, Finder, breaks_build, score, summary, workers
from .market import market
from .optimizers import load_all
from .prices import Seen
from .pricing import fill_in
from .trade_links import Exact

STEPS = 12
ABOUT = {"runes": "runes and item quality", "tree and jewels": "passives and jewels", "gear": "gear and uniques",
         "skills": "skills and support gems", "crafting": "what you could craft"}
SURE = 0.8  # gambles below this chance are the player's call
CHECKS = 5         # prices to ask for at once
CONSIDERED = 12    # unpriced ideas to weigh against the plan
WHOLE = 0.2        # a whole budget should buy at least about this much (score), so one small gain is not worth all of it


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
    check: list      # [(Proposal, most Exalted Orbs it is worth)]: prices that could change the largest budget's plan
    market: object   # prices used
    your_call: list  # would help, but gives something up that the numbers miss
    seconds: dict    # source -> time taken
    failed: dict     # source -> error text
    found: object = None  # pass it to advise() again to choose anew without searching


@dataclass
class Found:
    proposals: list
    seconds: dict
    failed: dict
    versions: set    # names of uniques whose version sets the price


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


def hopeful(p):
    """Its numbers are a best case, so they say little next to the others'."""
    return any(d.startswith("PoB assumes the condition") for d in p.doubts)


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


def beside(finder, p, plan):
    """(gain, freed, others): what p adds to the plan if it were free, what the steps it replaces cost, and the
    (score, cost) of the steps that stay. None if it does not fit."""
    saved, start, first, mine, total, freed, others = finder.pob.api.save(), finder.base, len(finder.steps), places(p), 0.0, 0.0, []
    try:
        for step in [p] + plan.steps:
            if step is not p and clash(places(step), mine):
                freed += spend(step)
                continue
            undo, done = finder.pob.api.save(), len(finder.steps)
            new = finder.pob.equip() if all(finder.apply_change(c) for c in step.changes) else None
            if new is None or breaks_build(new, finder.base):
                if step is p: return None
                finder.pob.api.restore(undo)
                del finder.steps[done:]
                freed += spend(step)
                continue
            gain = score(new, finder.base, finder.goal) * step.chance
            finder.base = new
            total += gain
            if step is not p: others.append((gain, spend(step)))
        return total - plan.score, freed, others
    finally:
        finder.pob.api.restore(saved)
        del finder.steps[first:]
        finder.base = start


def displaced(gain, others):
    """The most money that giving up some of the other steps frees without losing more than `gain`."""
    paid = [x for x in others if x[1] > 0]
    sets = (c for n in range(len(paid) + 1) for c in combinations(paid, n))
    return max(sum(cost for _, cost in c) for c in sets if sum(g for g, _ in c) <= gain)


def to_check(finder, unpriced, plan):
    """[(Proposal, most it is worth)] for the few unpriced ideas that add most to the plan. What the plan leaves unspent
    is shared out by how much each one adds; beyond that, one is worth the steps it could replace."""
    rated = []
    for p in unpriced[:CONSIDERED]:
        if (found := beside(finder, p, plan)) and found[0] >= MIN_SCORE: rated.append((p, *found))
    rated.sort(key=lambda x: -x[1])
    together = []
    for p, gain, *_ in rated:
        if not any(clash(places(p), places(q)) for q, _ in together): together.append((p, gain))
    left, out, shown = plan.budget - plan.spent, [], []
    for p, gain, freed, others in rated:
        if len(out) == CHECKS: break
        if any(clash(places(p), x) for x in shown): continue  # the next best shows up once this one is priced
        rivals = sum(g for q, g in together if q is not p and not clash(places(p), places(q)))
        worth = min(plan.budget, freed + max(left * gain / max(gain + rivals, WHOLE), displaced(gain, others)))
        if worth <= p.cost.low: continue  # finishing it alone costs more
        out.append((p, worth - p.cost.low)); shown.append(places(p))
    return out


def search(finder, options, tell):
    """Everything the specialists propose, not priced yet."""
    out = Found([], {}, {}, set(options["exact"].versions))
    for name, propose in [("runes", runes)] + [(m.NAME, m.propose) for m in load_all()]:
        tell(f"Looking at {ABOUT.get(name, name)}")
        t = time.perf_counter()
        try:
            out.proposals += propose(finder, options)
        except Exception as e:  # one broken specialist must not cost the player the rest
            out.failed[name] = f"{type(e).__name__}: {e}"
        out.seconds[name] = time.perf_counter() - t
        check = finder.pob.equip()[0]["FightDPS"]
        if abs(check - finder.base[0]["FightDPS"]) > 1e-6 * max(1, check):
            raise RuntimeError(f"{name} changed the build")
    return out


def advise(xml, budgets, goal="balanced", options=None, parry_every=PARRY_EVERY, keep=5, tell=lambda text: None, seen=None, found=None):
    """tell(text) is called as the work moves on, for showing progress. seen: the player's own prices. found: the `found`
    of earlier Advice for the same build, goal and parry_every, to choose again with other prices or budgets quickly."""
    options = dict(options or {})
    prices = options.setdefault("market", market())
    options.setdefault("league", prices.league or "Standard")
    with workers(xml, goal, parry_every) as pool:
        finder = Finder(xml, goal, parry_every, pool)
        if found is None:
            options["exact"] = Exact(finder.pob, options["league"])
            found = search(finder, options, tell)
        else:
            load_all()  # registers the kinds of change
        tell("Choosing what is worth your money")
        judged = finder.judge(fill_in([again(p) for p in found.proposals], prices, seen or Seen(), found.versions))
        plans = choose(finder, judged, budgets)
        check = to_check(finder, [p for p in judged if p.cost.likely is None and sure(p)], plans[-1])
    judged.sort(key=hopeful)  # stable: the best stays first otherwise
    best = {name: [p for p in judged if p.source == name][:keep] for name in found.seconds}
    return Advice(plans, best, check, prices, [p for p in judged if not sure(p)], found.seconds, found.failed, found)
