"""Usage: compare.py mybuild.xml [others ...] [--goal offense|balanced|defense] [--opener | --parry-every SECONDS]

others: build files, text files with copied Path of Building codes, or folders of them. Default: builds/top, where
scripts/collect.py saves what you copy. Shows how the builds measure up, what the others share that you lack, and which of
their choices would help your build."""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.compare import ENOUGH, SHOWN, common, compare, read
from engine.free_fixes import GOALS, PARRY_EVERY, WORKERS
from engine.market import market

NAMES = {"EnergyShield": "Energy Shield", "EffectiveBlockChance": "Block %", "FireResist": "Fire res", "ColdResist": "Cold res",
         "LightningResist": "Lightning res", "ChaosResist": "Chaos res", "EffectiveMovementSpeedMod": "Move speed", "SpiritUnreserved": "Free Spirit"}
ADVICE = {"offense": "Your damage lags further behind than your survival: work on damage first.",
          "defense": "Your survival lags further behind than your damage: work on defences first.",
          "balanced": "Your damage and survival are in step with each other: improve both."}


def number(x):
    return f"{x / 1e6:.2f}M" if abs(x) >= 1e6 else f"{x / 1e3:.0f}k" if abs(x) >= 1e4 else f"{x:.2f}" if 0 < abs(x) < 10 else f"{x:.0f}"


def table(builds):
    rows = [("Damage/s", [b.stats["dps"] for b in builds]), ("Effective HP", [b.stats["ehp"] for b in builds]),
            ("Weakest hit", [b.stats["weakest_hit"] for b in builds]), ("  of type", [b.stats["weakest"] for b in builds])]
    rows += [(NAMES.get(k, k), [b.more[k] for b in builds]) for k in SHOWN if any(b.more[k] for b in builds)]
    print(" " * 14 + "".join(f"{h:>11}" for h in ["you"] + [f"#{i}" for i in range(1, len(builds))]))
    for name, values in rows:
        print(f"{name:14}" + "".join(f"{v if isinstance(v, str) else number(v):>11}" for v in values))


def show(idea, c, rate):
    pct = lambda k: f"{100 * (idea.after[k] / c.mine.stats[k] - 1):+.0f}%" if c.mine.stats[k] else "n/a"
    price = "" if not idea.price else f"  (from ~{idea.price / rate:.2g} div)" if rate and idea.price >= rate else f"  (from ~{idea.price:.2g} ex)"
    who = ", ".join(f"#{c.others.index(b) + 1}" for b in {id(b): b for b in idea.users}.values())
    print(f"* {idea.change.title}{price}\n     damage {pct('dps')}  EHP {pct('ehp')}  weakest hit {pct('weakest_hit')}   used by {who}")
    if idea.kind != "support":
        for l in idea.change.gains[:8]: print(f"       + {l}")
    for x in idea.issues: print(f"       ! {x}")
    for x in idea.change.doubts: print(f"       ? {x}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("build"); ap.add_argument("others", nargs="*", default=["builds/top"])
    ap.add_argument("--goal", choices=GOALS, help="judge ideas by this instead of by what your balance suggests")
    ap.add_argument("--parry-every", type=float, default=PARRY_EVERY); ap.add_argument("--opener", action="store_true")
    ap.add_argument("--top", type=int, default=6, help="ideas shown per kind")
    args = ap.parse_args()
    if missing := [p for p in [args.build, *args.others] if not Path(p).exists()]:
        sys.exit(f"Not found: {', '.join(missing)}. Copy some builds first with scripts/collect.py.")
    mine, others = read([args.build]), read(args.others)
    if not mine: sys.exit(f"No Path of Building build in {args.build}")
    others = [o for o in others if o[1] != mine[0][1]]
    if not others: sys.exit("No Path of Building codes found to compare with")
    prices = market()
    c = compare(mine[0][1], others, args.goal, None if args.opener else args.parry_every, prices)
    print("\n=== Builds ===\n you " + c.mine.label)
    for i, b in enumerate(c.others, 1):
        print(f"  #{i} {b.label}   [{b.name}]" + ("" if b in c.alike else "   other main skill: compare with care"))
    for b in [c.mine, *c.others]:
        if b.switched: print(f"  ! {b.name}: judged on {b.skill}, which does far more damage than the export's main skill")
        extra = sorted(set(b.about["ticked"]) - set(c.mine.about["ticked"]))
        if extra: print(f"  ! {b.name} also assumes in PoB: {', '.join(extra[:8])}")
    for b in c.failed: print(f"  ! left out {b.name}: {b.error}")
    print("\n=== Side by side (same enemy for all) ==="); table([c.mine, *c.others])
    print("\n=== Balance ===")
    if c.alike:
        print(f"Compared with the middle of the {len(c.alike)} build(s) that use {c.mine.skill}: your damage is {100 * c.offence:.0f}% of theirs, "
              f"your survival {100 * c.defence:.0f}%.\n{ADVICE[c.goal]}")
        if len(c.alike) < 3: print("That is few to judge by: copy a couple more like yours.")
    else:
        print(f"None of these builds uses {c.mine.skill}, so there is nothing fair to weigh yours against. Copy some that do.")
    print(f"\n=== Used by at least {100 * ENOUGH:.0f}% of them, not by you ===")
    for title, what in (("Notables", lambda b: b.notables()), ("Uniques", lambda b: b.uniques()), ("Skills", lambda b: b.gems()),
                        (f"Supports in {c.mine.skill}", lambda b: b.supports(c.mine.skill))):
        found = common(c.mine, c.alike or c.others, what)
        if found: print(f"{title}: " + ", ".join(f"{x} ({n}/{len(c.alike or c.others)})" for x, n in found[:15]))
    rate = prices.price("Divine Orb")
    print(f"\n=== Their choices, tried on your build (goal: {args.goal or c.goal}) ===")
    ready = [i for i in c.ideas if not i.issues and not i.change.doubts]
    for title, group in (("Works as it is", ready), ("Helps, but needs something else fixed or judged first", [i for i in c.ideas if i not in ready])):
        for kind in ("item", "passive", "support"):
            some = [i for i in group if i.kind == kind][:args.top]
            if some: print(f"\n-- {title}: {kind}s --")
            for i in some: show(i, c, rate)
    if not c.ideas: print("Nothing they do differently helps your build on its own.")
