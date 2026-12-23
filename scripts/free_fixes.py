"""Usage: free_fixes.py build.xml [--goal offense|balanced|defense] [--steps N] [--opener | --parry-every SECONDS]"""
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.free_fixes import GOALS, PARRY_EVERY, find, summary

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("build"); ap.add_argument("--goal", choices=GOALS, default="balanced"); ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--parry-every", type=float, default=PARRY_EVERY, help="seconds between parries (and marks) on a boss (default %(default)s)")
    ap.add_argument("--opener", action="store_true", help="judge one parry window of burst instead of a long fight")
    args = ap.parse_args()
    t = time.perf_counter()
    r = find(Path(args.build).read_bytes(), args.goal, args.steps, parry_every=None if args.opener else args.parry_every)
    pct = lambda a, b, k: f"{100 * (a[k] / b[k] - 1):+.1f}%" if b[k] else "n/a"
    def line(new, old):
        return (f"DPS {pct(new, old, 'dps')}  EHP {pct(new, old, 'ehp')}  weakest hit {pct(new, old, 'weakest_hit')}"
                f" ({new['weakest']} {new['weakest_hit']:.0f})")
    before, after = r.before, r.after
    first, last = summary(before), summary(after)
    print(f"Before: DPS {first['dps']:.0f}  EHP {first['ehp']:.0f}  weakest hit {first['weakest']} {first['weakest_hit']:.0f}\n")
    print(f"Damage counted ({r.fight['opener']:.1f}s opener, {first['dps'] * r.fight['opener']:.0f} total):" if r.fight.get("opener") else "Damage counted (long boss fight):")
    for a in r.fight["allies"]:
        rage = "" if not a.get("maxRage") else f", average Rage {a['averageRage']:.0f}/{a['maxRage']:.0f}" if a.get("averageRage") is not None else f", Rage {a['rage']:.0f}/{a['maxRage']:.0f}" + (f" after {a['rageSeconds']:.0f}s" if a.get("rageSeconds") else "") + ("" if a["rageHolds"] else " (attacks too slowly to hold it!)")
        print(f"  {a['name']}: hits {a['dps']:.0f}{' while Parried' if a.get('parried') else ''}{rage}")
    best = {k: max(r.fight["allies"], key=lambda a: a[k]) for k in ("bleed", "poison", "ignite")}
    print("  Strongest only: " + ", ".join(f"{k} {a[k]:.0f} ({a['name']})" for k, a in best.items() if a[k]))
    if r.fight.get("parry"):
        q = r.fight["parry"]
        print(f"  Parried: +{100 * q['more']:.0f}% hits for {q['seconds']:.1f}s, {100 * q['uptime']:.0f}% of the time" + (" (one parry at the start)" if r.fight.get("opener") else " (ticked in PoB)" if q["always"] else f" at a parry every {q['every']:g}s"))
    print("  Enemy is: " + ", ".join(f"{e['name']} {100 * e['uptime']:.0f}%" + (" (ticked in PoB, no source found)" if e["pinned"] else "") for e in r.fight["effects"] if e["uptime"] >= 0.02))
    if r.fight["groundShock"]: print(f"  Shocked includes Charged Mark's ground")
    if r.uncounted: print("  Left out: " + "; ".join(f"{u['label']} ({', '.join(u['from'])}) would add {100 * u['gain']:.0f}%" for u in r.uncounted))
    print()
    def show(label, c):
        print(f"{label} {c.title}\n   {line(c.after, c.before)}")
        for sign, lines in (("+", c.gains), ("-", c.losses), ("?", c.doubts)):
            for l in lines:
                if l: print(f"     {sign} {l}")
    for n, c in enumerate(r.steps, 1): show(f"{n}.", c)
    print(f"\nAll together: {line(last, first)}")
    p, q = after[0], before[0]
    for k in ("Life", "EnergyShield", "Mana", "SpiritUnreserved", "Str", "Dex", "Int"):
        if abs(p[k] - q[k]) > 1e-6: print(f"  {k}: {q[k]:.0f} -> {p[k]:.0f}")
    if after[1].get("Life") and after[1]["Life"] != before[1]["Life"]: print(f"  Companion life: {before[1]['Life']:.0f} -> {after[1]['Life']:.0f}")
    if r.tradeoffs: print("\nYour call (not included above):")
    for c in r.tradeoffs: show("*", c)
    print(f"[{time.perf_counter() - t:.0f}s]", file=sys.stderr)
