"""Checks the planner against real crafts: write down what each finished item took, then compare with what it promised.

  python scripts/craft_log.py add "attack speed + crit Sapphire" --used 85 --expected 98.5
  python scripts/craft_log.py

--used and --expected count the same thing for one finished item: the orb tried over and over, or Exalted Orbs spent.
Log every craft, also the abandoned ones (--failed), or the luck of the good ones will hide wrong odds.
"""
import argparse, json, random
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "builds" / "crafts.json"  # private: builds/ is not in the repository


def spread(hits, runs=4000, seed=1):
    """How far used/expected strays by luck alone, 9 times out of 10, after this many finished items."""
    rng = random.Random(seed)
    ratios = sorted(sum(rng.expovariate(1) for _ in range(hits)) / hits for _ in range(runs))
    return ratios[int(runs * .05)], ratios[int(runs * .95)]


def verdict(crafts):
    hits = sum(not c["failed"] for c in crafts)
    if not hits: return "No finished item logged yet."
    ratio = sum(c["used"] / c["expected"] for c in crafts) / hits
    low, high = spread(hits)
    text = f"{hits} finished: you used {ratio:.2f}x what the planner expected. Luck alone gives {low:.2f}x to {high:.2f}x.\n"
    if ratio > high: return text + "More than luck explains: the real odds look worse than assumed."
    if ratio < low: return text + "Less than luck explains: the real odds look better than assumed."
    return text + ("Fits the planner." if hits >= 10 else "Fits the planner, but it takes about 10 finished items to say much.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("add", nargs="?", choices=["add"]); ap.add_argument("what", nargs="?")
    ap.add_argument("--used", type=float); ap.add_argument("--expected", type=float); ap.add_argument("--failed", action="store_true")
    a = ap.parse_args()
    crafts = json.loads(FILE.read_text("utf-8")) if FILE.exists() else []
    if a.add:
        if not a.what or a.used is None or not a.expected: ap.error("add needs a description, --used and --expected")
        crafts.append({"what": a.what, "used": a.used, "expected": a.expected, "failed": a.failed})
        FILE.write_text(json.dumps(crafts, indent=1), "utf-8")
    for c in crafts: print(f"  {c['what']}: used {c['used']:g}, expected {c['expected']:g}{' (abandoned)' if c['failed'] else ''}")
    print(verdict(crafts))


if __name__ == "__main__":
    main()
