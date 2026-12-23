"""Usage: free_fixes.py build.xml [--goal offense|balanced|defense] [--steps N]"""
import argparse, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.free_fixes import GOALS, find, summary

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("build"); ap.add_argument("--goal", choices=GOALS, default="balanced"); ap.add_argument("--steps", type=int, default=8)
    args = ap.parse_args()
    t = time.perf_counter()
    r = find(Path(args.build).read_bytes(), args.goal, args.steps)
    pct = lambda a, b, k: f"{100 * (a[k] / b[k] - 1):+.1f}%" if b[k] else "n/a"
    def line(new, old):
        return (f"DPS {pct(new, old, 'dps')}  EHP {pct(new, old, 'ehp')}  weakest hit {pct(new, old, 'weakest_hit')}"
                f" ({new['weakest']} {new['weakest_hit']:.0f})")
    before, after = r.before, r.after
    b, a = summary(before), summary(after)
    print(f"Before: DPS {b['dps']:.0f}  EHP {b['ehp']:.0f}  weakest hit {b['weakest']} {b['weakest_hit']:.0f}\n")
    for text in r.assumptions: print(f"Assumes {text}.\n")
    def show(label, c):
        print(f"{label} {c.title}\n   {line(c.after, c.before)}")
        for sign, lines in (("+", c.gains), ("-", c.losses), ("?", c.doubts)):
            for l in lines:
                if l: print(f"     {sign} {l}")
    for n, c in enumerate(r.steps, 1): show(f"{n}.", c)
    print(f"\nAll together: {line(a, b)}")
    p, q = after[0], before[0]
    for k in ("Life", "EnergyShield", "Mana", "SpiritUnreserved", "Str", "Dex", "Int"):
        if abs(p[k] - q[k]) > 1e-6: print(f"  {k}: {q[k]:.0f} -> {p[k]:.0f}")
    if after[1].get("Life") and after[1]["Life"] != before[1]["Life"]: print(f"  Companion life: {before[1]['Life']:.0f} -> {after[1]['Life']:.0f}")
    if r.tradeoffs: print("\nYour call (not included above):")
    for c in r.tradeoffs: show("*", c)
    print(f"[{time.perf_counter() - t:.0f}s]", file=sys.stderr)
