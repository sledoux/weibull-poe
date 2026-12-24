"""The crafting pro: the cheapest way to make an item, what it costs on average, and which half-made bases are worth buying.

  python scripts/craft.py --base "Sapphire" --want "minions have increased attack and cast speed" --want "minion critical damage"
  python scripts/craft.py --base "Sapphire Ring" --want "maximum life@3" --want "fire resistance@3" --maybe "chaos resistance@2" --need 3
  python scripts/craft.py --base "Sapphire" --want ... --have "attack and cast speed" --fractured --junk 2 1 --paid 2 --sell 8

--want takes words of the modifier; @N accepts its best N tiers (default 3). --paid and --sell are in Divine Orbs.
Needs a build export only to load Path of Building's data (--build, default: the first file in builds/).
"""
import argparse, itertools, re, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.craft_data import Reader, show
from engine.free_fixes import Finder
from engine.market import Market, market
from engine.planner import FRACTURED, JUNK, LOW, PLAIN, PLAIN_BASE, Planner, TooLarge, Want
from engine.trade_links import url
from engine.weights import weights


def words(text): return re.findall(r"[a-z]+", text.lower())


def find(base, asked, must):
    text, _, tiers = asked.partition("@")
    def fits(m): return all(any(x.startswith(w.rstrip("s")) for x in words(show(m))) for w in words(text))
    found = [m for m in base.mods["Item"] + base.mods["Desecrated"] if m.level <= base.item.level and fits(m)]
    groups = {}
    for m in found: groups.setdefault((m.side, m.group), []).append(m)
    if len(groups) > 1:  # prefer the modifier that says little else
        least = min(len(words(show(m))) for m in found)
        groups = {k: ms for k, ms in groups.items() if min(len(words(show(m))) for m in ms) == least}
    if len(groups) != 1:
        options = sorted({show(m) for m in found}) if found else sorted({show(max(g, key=lambda m: m.level)) for g in _families(base).values()})
        sys.exit(f'"{text}" fits {"several modifiers" if found else "nothing"} on {base.info["base"]}. Choose from:\n  ' + "\n  ".join(options))
    family = next(iter(groups.values()))
    levels = sorted({m.level for m in family})[-int(tiers or 3):]
    return Want(tuple(m for m in family if m.level in levels), must)


def _families(base):
    out = {}
    for m in base.mods["Item"] + base.mods["Desecrated"]:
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


def link(planner, state, league):
    filters = []
    for code, flag in state[1]:
        if code >= LOW: continue
        mod = planner.wants[code].lowest
        for hash_, line in mod.hashes:
            low = re.search(r"\(?(-?\d+(?:\.\d+)?)", line)
            kind = "fractured" if flag == FRACTURED else "explicit"
            filters.append({"id": f"{kind}.stat_{hash_}"} | ({"value": {"min": float(low[1])}} if low else {}))
    query = {"status": {"option": "securable"}, "type": planner.info["base"], "stats": [{"type": "and", "filters": filters}],
             "filters": {"type_filters": {"filters": {"rarity": {"option": state[0].lower()}, "ilvl": {"min": planner.level}}},
                         "misc_filters": {"filters": {"corrupted": {"option": "false"}}}}}
    return url(query, league)


def run(job):
    base, wants, need, prices, plain, only, odds, start, paid, first = job
    p = Planner(base, wants, need, prices, base_price=plain, only=only, **odds)
    mine = p.state("RARE", *start) if start else None
    plan = p.solve((bases(p) if first and len(wants) < 5 else []) + ([mine] if mine else []), (mine, paid) if mine and paid is not None else None)
    return p, plan, mine


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True); ap.add_argument("--ilvl", type=int, default=82)
    ap.add_argument("--want", action="append", default=[], help="must be on the item")
    ap.add_argument("--maybe", action="append", default=[], help="good to have; see --need")
    ap.add_argument("--need", type=int, help="how many of --want and --maybe together are enough")
    ap.add_argument("--have", action="append", default=[], help="already on the base you would buy")
    ap.add_argument("--fractured", action="store_true", help="the first --have is fractured")
    ap.add_argument("--junk", type=int, nargs=2, default=(0, 0), metavar=("PREFIXES", "SUFFIXES"))
    ap.add_argument("--paid", type=float, help="price of that base, in Divine Orbs"); ap.add_argument("--sell", type=float, help="what the result sells for")
    ap.add_argument("--plain", type=float, default=PLAIN_BASE, help="Exalted Orbs per plain base, including what your time is worth")
    ap.add_argument("--only", action="append", help="allow only these materials, e.g. \"Chaos Orb\"; \"base\" for new plain bases")
    ap.add_argument("--league"); ap.add_argument("--build"); ap.add_argument("--bases", type=int, default=6)
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    prices = Market(a.league) if a.league else market()
    divine = prices.price("Divine Orb") or sys.exit("No prices: " + str(prices.error))
    div = lambda ex: f"{ex / divine:.2f} div" if ex >= divine / 10 else f"{ex:.0f} ex"
    path = a.build or next(iter(sorted(Path(__file__).resolve().parent.parent.glob("builds/*.xml"))), None) or sys.exit("Needs --build")
    base = Reader(Finder(Path(path).read_bytes(), "balanced", None, None)).read("x", f"Rarity: NORMAL\n{a.base}\nItem Level: {a.ilvl}\nImplicits: 0")
    if not base: sys.exit(f"Path of Building does not know the base {a.base}")
    wants = [find(base, w, True) for w in a.want] + [find(base, w, False) for w in a.maybe]
    listed, known = weights(base.info, base.mods["Item"] + base.mods["Desecrated"])
    have = [next((i for i, w in enumerate(wants) if set(w.mods) & set(find(base, h, True).mods)), None) for h in a.have]
    if None in have: sys.exit("--have must be one of the wanted modifiers")
    models = [("PoE2DB's community estimates", dict(weights=listed))] if listed else []
    models += [("every tier equally likely", dict(model="equal")), ("high tiers rarer", dict(model="rare tops"))]
    if len(wants) >= 5: models = models[:1]  # each of these takes about a minute
    start = (tuple((i, FRACTURED if k == 0 and a.fractured else PLAIN) for k, i in enumerate(have)), tuple(a.junk)) if have else None
    jobs = [(base, wants, a.need, prices, a.plain, a.only, m[1], start, a.paid * divine if a.paid is not None else None, m is models[0]) for m in models]
    try:
        with ProcessPoolExecutor(3) as pool: results = list(pool.map(run, jobs))
    except (TooLarge, ValueError) as e: sys.exit(str(e))
    p, plan, mine = results[0]
    print(f"{prices.basis()}: 1 divine = {divine:.0f} ex")
    print(f"Odds: {models[0][0]}" + (f" ({known:.0%} of this base's modifiers; the rest get a middle weight)" if listed else "; PoE2DB has no weights for this base"))
    print(f"\n=== Goal: {a.base}, item level {a.ilvl}, " + (f"{p.need} of:" if p.need < len(wants) else "all of:"))
    for w in wants: print(f"  {w.side.lower()}: {w.name} or better{'' if w.must else '  (optional)'}")
    start = mine or plan.start
    if not p.converged: print("\nWarning: the calculation did not settle, so these numbers are rough.")
    middle = plan.values[start]
    costs, used, visits = p.play(plan, start)
    others = [r[1].values[r[2] or r[1].start] for r in results]
    print(f"\n=== Cheapest way from {p.describe(start)} ===")
    if mine is None: print(f"(a plain base, taken as {a.plain:g} ex; change it with --plain)")
    print(f"Crafting cost per finished item: {div(middle)} on average" + (f" ({div(min(others))} to {div(max(others))} under other odds)." if max(others) > min(others) * 1.001 else "."))
    if len(costs) >= 200:
        print(f"Half the time {div(costs[len(costs) // 2])} is enough; 1 in 10 costs more than {div(costs[int(len(costs) * .9)])}.")
    if a.paid is not None: print(f"With the base at {a.paid:g} div: {div(middle + a.paid * divine)} in total.")
    if a.sell is not None:
        gain = a.sell * divine - middle - (a.paid or 0) * divine
        print(f"Sold at {a.sell:g} div: {'profit' if gain >= 0 else 'LOSS'} of {div(abs(gain))} per item on average, before unsold ones.")
    print("\nWhat to do in each case (most used first):")
    for s, act, n in sorted(visits, key=lambda v: -v[2])[:12]: print(f"  {n:6.1f}x  {p.describe(s)}\n           -> {act}")
    print("\nMaterials per finished item, on average:")
    for name, n in sorted(used.items(), key=lambda kv: -kv[1])[:14]: print(f"  {n:7.1f}  {name}")
    print(f"\n=== Bases worth buying: pay less than this and it beats starting from a plain one ===")
    fresh = plan.values.get(p.state(), 0)
    offers = sorted(((fresh + p.base_price - plan.values[s], s) for s in bases(p) if s in plan.values), key=lambda x: -x[0])
    shown = set()
    for worth, s in offers:
        key = frozenset(x for x in s[1] if x[0] < JUNK)
        if key in shown or worth < 5: continue
        shown.add(key)
        print(f"  up to {div(worth)}: {p.describe(s)}\n     then {div(plan.values[s])} of crafting, starting with: {plan.policy[s][0]}\n     {link(p, s, prices.league)}")
        if len(shown) >= a.bases: break
    if p.missing: print("\nNot considered, no price: " + ", ".join(sorted(p.missing)))
    print("\nNot considered: Omen of Whittling, Bloodvials, alloys, corruption. Odds are estimates; nobody publishes the real ones.")


if __name__ == "__main__":
    main()
