"""Usage: advise.py build.xml --budget 5 [--budget 100 ...] [--price "title=ex"] [--goal offense|balanced|defense] [--opener | --parry-every SECONDS]

Budgets are in Divine Orbs; --price tells it what something unpriced costs, in Exalted Orbs. --opener judges damage over one parry window instead of a long fight."""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.advisor import advise
from engine.free_fixes import GOALS, PARRY_EVERY
from engine.market import Market, market


def effect(p):
    pct = lambda k: f"{100 * (p.after[k] / p.before[k] - 1):+.1f}%" if p.before[k] else "n/a"
    return f"DPS {pct('dps')}  EHP {pct('ehp')}  weakest hit {pct('weakest_hit')} ({p.after['weakest']} {p.after['weakest_hit']:.0f})"


def price(p):
    if p.cost.likely is None: return "price unknown"
    if not p.cost.likely: return "free"
    chance = "" if p.chance >= 0.995 else f", {100 * p.chance:.0f}% chance"
    return f"~{p.cost.likely:.3g} ex ({p.cost.low:.3g}-{p.cost.high:.3g}, {p.cost.basis}{chance})"


def show(mark, p, how=True):
    print(f"{mark} [{p.source}] {p.title}\n     {price(p)}  |  {effect(p)}")
    for l in (p.how if how else []): print(f"       - {l}")
    for l in p.links: print(f"       {l}")
    for d in p.doubts: print(f"       ? {d}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("build"); ap.add_argument("--budget", type=float, action="append", required=True)
    ap.add_argument("--goal", choices=GOALS, default="balanced")
    ap.add_argument("--parry-every", type=float, default=PARRY_EVERY)
    ap.add_argument("--opener", action="store_true")
    ap.add_argument("--price", action="append", default=[], metavar="TITLE=EX")
    ap.add_argument("--league", help="for trade links and prices")
    args = ap.parse_args()
    prices = market() if not args.league else Market(args.league)
    rate = prices.price("Divine Orb")
    if not rate: sys.exit("No Divine Orb price: " + (prices.error or prices.basis()))
    known = {t: float(ex) for t, ex in (p.rsplit("=", 1) for p in args.price)}
    print(f"{prices.basis()}: 1 divine = {rate:.0f} ex")
    a = advise(Path(args.build).read_bytes(), [b * rate for b in args.budget], args.goal, {"market": prices, "prices": known}, None if args.opener else args.parry_every)
    for plan in a.plans:
        print(f"\n=== Best plan for {plan.budget / rate:g} div (spends ~{plan.spent / rate:.3g} div) ===")
        for n, p in enumerate(plan.steps, 1): show(f"{n}.", p)
        print(f"  All together: {effect(plan)}" if plan.steps else "  Nothing priced helps within this budget.")
    w = a.wishlist
    print(f"\n=== Wishlist: best combination within {w.budget / rate:g} div if the unpriced items are affordable ===")
    for n, p in enumerate(w.steps, 1): show(f"{n}.", p)
    if w.steps: print(f"  All together: {effect(w)}")
    print("\n=== Best single idea from each specialist ===")
    for name, found in a.best.items():
        if found: show("*", found[0], how=False)
        else: print(f"* [{name}] {a.failed.get(name) or 'nothing found'}")
    for title, found in (("Worth pricing", a.unpriced), ("Your call", a.your_call)):
        if found: print(f"\n=== {title} ===")
        for p in found[:6]: show("*", p)
    print("\n" + ", ".join(f"{k} {v:.0f}s" for k, v in a.seconds.items()), file=sys.stderr)
