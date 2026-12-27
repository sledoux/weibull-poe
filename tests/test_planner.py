"""Is the crafting planner right? Hand-worked cases, and its plans played out on whole items by the separate simulator."""
import random, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import crafting as craft
from engine.craft_data import Reader, show
from engine.crafting import Affix, Item, Mod
from engine.free_fixes import Finder
from engine.planner import CRAFTED, DESECRATED, FRACTURED, JUNK, LOW, PLAIN, Planner, Want
from engine.weights import key, read_page
from scripts.craft_log import verdict

PRICES = {"Bloodvial of Rithva": 12, "Auric Gold": 60, "Omen of Putrefaction": 14, "Omen of Whittling": 1160, "Orb of Transmutation": .2, "Greater Orb of Transmutation": .5, "Orb of Augmentation": .25, "Greater Orb of Augmentation": .5,
          "Regal Orb": 1, "Greater Regal Orb": 2, "Exalted Orb": 1, "Greater Exalted Orb": 6.5, "Chaos Orb": 12, "Greater Chaos Orb": 35,
          "Orb of Annulment": 120, "Preserved Cranium": 50, "Preserved Collarbone": 77, "Fracturing Orb": 740,
          "Greater Essence of Insulation": 2, "Greater Essence of Ruin": 7}


class Prices:
    price = staticmethod(PRICES.get)


class Base:
    """A made-up base: `families` = {(side, name): [levels]}."""
    def __init__(self, families, jewel=False):
        mods = [Mod(f"{g}{l}", side, g, l, (f"{g} {l}",)) for (side, g), levels in families.items() for l in levels]
        self.item, self.mods = Item(82, jewel=jewel), {"Item": mods, "Desecrated": []}
        self.essences, self.emotions = [], []
        self.info = {"type": "Jewel" if jewel else "Ring", "weapon": False, "armour": False, "base": "Test", "tags": []}
    def want(self, *groups): return [Want(tuple(m for m in self.mods["Item"] if m.group == g)) for g in groups]


def small(prefixes, suffixes, **kw):
    return Base({("Prefix", f"p{i}"): [1] for i in range(prefixes)} | {("Suffix", f"s{i}"): [1] for i in range(suffixes)}, **kw)


class ByHand(unittest.TestCase):
    def cost(self, base, wants, start, only, **kw):
        p = Planner(base, wants, market=Prices, only=only, **kw)
        s = p.state(*start)
        plan = p.solve([s], (s, 0.0))
        self.assertTrue(p.converged)
        return p, plan.values[s]

    def test_one_open_place(self):
        # Fractured s0, two useless prefixes, one useless suffix: Chaos must take the suffix (1 in 3), then hit s1 out of 9.
        b = small(5, 10, jewel=True)
        _, cost = self.cost(b, b.want("s0", "s1"), ("RARE", [(0, FRACTURED)], (2, 1)), ["Chaos Orb"])
        self.assertAlmostEqual(cost, 12 * 3 * 9, places=4)

    def test_exalt_or_new_base(self):
        # One try at 1 in 14 (5 prefixes, 9 other suffixes); a miss is thrown away for a base of 30.
        b = small(5, 10, jewel=True)
        p = Planner(b, b.want("s0", "s1"), market=Prices, only=["Exalted Orb"])
        s = p.state("RARE", [(0, PLAIN)])
        # First add: 1/14. If a prefix came (5/14) there is a second try among 4 + 9, and after another prefix a third among 9.
        third, second = 1 / 9, None
        second = 1 / 13 + 4 / 13 * third
        win, tries = 1 / 14 + 5 / 14 * second, 1 + 5 / 14 * (1 + 4 / 13)
        self.assertAlmostEqual(p.solve([s], (s, 30.0)).values[s], (tries + (1 - win) * 30) / win, places=4)

    def test_weights_and_tiers(self):
        b = Base({("Prefix", "life"): [1, 50, 80], ("Prefix", "mana"): [1]})
        life = [m for m in b.mods["Item"] if m.group == "life"]
        weights = {m: 100 for m in b.mods["Item"]} | {life[2]: 25}
        p = Planner(b, [Want((life[2],))], market=Prices, weights=weights)
        got = p.add(("RARE", ()))
        self.assertAlmostEqual(got["RARE", ((0, PLAIN),)], 25 / 325)
        self.assertAlmostEqual(got["RARE", ((LOW, PLAIN),)], 200 / 325)
        self.assertAlmostEqual(p.add(("RARE", ()), floor=50)["RARE", ((0, PLAIN),)], 25 / 225)

    def test_impossible(self):
        b = small(2, 2, jewel=True)
        with self.assertRaises(ValueError): Planner(b, b.want("s0", "s1"), market=Prices, only=["Orb of Annulment"]).solve()


class OnRealItems(unittest.TestCase):
    """The simulator knows nothing of the planner: it moves real modifiers around by the rules in crafting.py."""
    @classmethod
    def setUpClass(cls):
        # The same pools come up over and over: remember their odds, which changes nothing but the time taken.
        plain, known = craft.odds, {}
        def odds(item, mods, side=None, floor=0, model="equal"):
            k = item.rarity, item.jewel, frozenset(a.mod for a in item.affixes), id(mods), side, floor, model
            if k not in known: known[k] = plain(item, mods, side, floor, model), mods  # kept, so its id is not used again
            return known[k][0]
        craft.odds = odds
        cls.addClassCleanup(setattr, craft, "odds", plain)
        cls.reader = Reader(Finder((ROOT / "builds" / "SaneSpirit.xml").read_bytes(), "balanced", None, None))

    def base(self, name): return self.reader.read("x", f"Rarity: NORMAL\n{name}\nItem Level: 82\nImplicits: 0")

    @staticmethod
    def best(b, text, tiers=99):
        family = [m for m in b.mods["Item"] + b.mods["Desecrated"] + b.mods["Bloodmarked"] if text in show(m).lower() and m.level <= 82]
        levels = sorted({m.level for m in family})[-tiers:]
        return Want(tuple(m for m in family if m.level in levels))

    def state(self, p, item):
        flag = lambda a: FRACTURED if a.fractured else CRAFTED if a.crafted else DESECRATED if a.desecrated else PLAIN
        return item.rarity, tuple(sorted((p.code(a.mod), flag(a)) for a in item.affixes))

    def do(self, p, plan, item, action, rng):
        orb, _, omen = action.partition(" + ")
        tier = 1 if orb.startswith("Greater ") else 2 if orb.startswith("Perfect ") else 0
        if "reforge" in action:
            junk = [a for a in item.affixes if p.code(a.mod) >= LOW and not a.desecrated]
            vial = next((a for a in junk if a.mod.side == "Suffix"), None) if orb.startswith("Bloodvial") else None
            rest = [] if vial and "and Auric" not in action else [a for a in junk if a is not vial]
            return craft.reforge(item, rest, p.pool, rng, 1, vial, [m for m in p.blood if "conquerors_maraketh_mod" in m.tags])
        if omen == "Omen of Putrefaction": return craft.putrefy(item, p.cursed, rng, lambda m: 1 if m in p.good else 0)
        side = {"Sinistral": "Prefix", "Dextral": "Suffix"}.get(omen.split(" ")[2] if omen else "")
        mods = p.pool
        if orb.endswith("Transmutation"): return craft.transmute(item, mods, rng, tier)
        if orb.endswith("Augmentation"): return craft.augment(item, mods, rng, tier)
        if orb.endswith("Regal Orb"): return craft.regal(item, mods, rng, tier)
        if orb.endswith("Exalted Orb"): return craft.exalt(item, mods, rng, tier)
        if orb.endswith("Chaos Orb"): return craft.chaos(item, mods, rng, tier, whittle="Whittling" in omen)
        if orb == "Orb of Annulment": return craft.annul(item, rng)
        if orb == "Fracturing Orb": return craft.fracture(item, rng)
        if "Essence" in orb: return craft.essence(item, next(m for n, m in p.sure(item.rarity) if n == orb), rng)
        if orb.startswith("Preserved"):
            rank = lambda m: 1 if m in p.good else 0
            return craft.desecrate(item, p.cursed, rng, rank)
        raise AssertionError(action)

    def compare(self, name, wants, only, runs, within, must=None, need=None, **kw):
        b = self.base(name)
        wants = [Want(self.best(b, *w).mods, need is None) for w in wants]
        p = Planner(b, wants, need, market=Prices, only=only, **kw)
        plan, rng, costs = p.solve(), random.Random(7), []
        self.assertTrue(p.converged)
        for _ in range(runs):
            item, spent = replace_blank(b.item), 0.0
            while not p.done(s := self.state(p, item)):
                action, uses, _ = plan.policy[s]
                if "base" in uses: item = replace_blank(b.item); spent += p.base_price; continue
                spent += p.price(uses)
                item = self.do(p, plan, item, action, rng)
            costs.append(spent)
        mean = sum(costs) / runs
        error = (sum((c - mean) ** 2 for c in costs) / runs) ** .5 / runs ** .5
        print(f"{name}: planner {plan.cost:.1f} ex, simulator {mean:.1f} +- {error:.1f} ex")
        if must: self.assertTrue(any(must in a for a, _, _ in plan.policy.values()), f"{must} is never used")
        self.assertLess(abs(mean - plan.cost), 3 * error + within * plan.cost)

    def test_jewel(self):
        self.compare("Sapphire", [("minions have (2-4)% increased attack",), ("minions have (16-24)% increased critical",)],
                     ["base", "Orb of Transmutation", "Orb of Augmentation", "Regal Orb", "Exalted Orb", "Chaos Orb", "Preserved Cranium", "Orb of Annulment"], 600, .03)

    def test_ring(self):
        self.compare("Sapphire Ring", [("to maximum life", 3), ("to fire resistance", 3), ("to chaos resistance", 2)],
                     ["base", "Greater Orb of Transmutation", "Greater Orb of Augmentation", "Greater Regal Orb", "Exalted Orb", "Greater Exalted Orb",
                      "Chaos Orb", "Greater Chaos Orb", "Greater Essence of Insulation", "Greater Essence of Ruin", "Fracturing Orb"], 600, .03)

    ROLL = ["base", "Greater Orb of Transmutation", "Greater Orb of Augmentation", "Greater Regal Orb", "Greater Exalted Orb"]

    def test_vial(self):
        self.compare("Sapphire Ring", [("to maximum life", 3), ("to fire resistance", 3), ("increased reservation efficiency",)],
                     self.ROLL + ["Bloodvial of Rithva", "Auric Gold"], 500, .05, "Bloodvial")

    def odds(self, name, wants, junk, action, runs=4000, need=None, **kw):
        """Uses one method again and again on the same real item and compares how it ends with the planner's odds."""
        b = self.base(name)
        p = Planner(b, [Want(self.best(b, *w).mods, need is None) for w in wants], need, market=Prices, **kw)
        def pick(text, level): return next(m for m in b.mods["Item"] if text in show(m).lower() and m.level == level)
        have = [Affix(w.lowest) for w in p.wants[:2]]
        item = Item(82, "RARE", tuple(have + [Affix(pick(*j)) for j in junk]))
        uses, expected = next((u, o) for n, u, o in p.moves(self.state(p, item)) if n == action)
        rng, seen = random.Random(3), {}
        for _ in range(runs):
            after = self.do(p, None, item, action, rng)
            s = self.state(p, after)
            if after.corrupted: s = "CORRUPTED", tuple(sorted((c, DESECRATED) for c, _ in s[1]))
            if after.corrupted and not p.done(s): s = "CORRUPTED", ()
            seen[s] = seen.get(s, 0) + 1 / runs
        merged = {}
        for s, q in expected.items(): merged[s] = merged.get(s, 0) + q
        wrong = sum(abs(merged.get(s, 0) - seen.get(s, 0)) for s in {*merged, *seen}) / 2
        good = lambda d: sum(q for s, q in d.items() if p.done(s))
        print(f"{action}: success planner {good(merged):.3f}, simulator {good(seen):.3f}; {wrong:.1%} of outcomes differ")
        self.assertLess(abs(good(merged) - good(seen)), 3 * (good(seen) / runs) ** .5 + .1 * good(seen) + .002)
        return wrong

    def test_putrefaction(self):
        self.odds("Sapphire Ring", [("to maximum life", 4), ("to fire resistance", 4), ("to maximum mana", 4), ("to cold resistance", 4), ("to lightning resistance", 4)],
                  [("to evasion rating", 1)], "Preserved Collarbone + Omen of Putrefaction", need=3)

    def test_bones(self):
        life, fire = ("to maximum life", 3), ("to fire resistance", 4)
        for side in ("", " + Omen of Dextral Necromancy"):
            self.assertLess(self.odds("Sapphire Ring", [life, fire, ("to cold resistance", 5)], [("to evasion rating", 1), ("to strength", 1)] if not side else
                                      [("to evasion rating", 1), ("to maximum mana", 1)], "Preserved Collarbone" + side), .07)

    def test_desecrated_only(self):
        self.odds("Sapphire Ring", [("to maximum life", 3), ("to fire resistance", 4), ("strength and dexterity",)],
                  [("to evasion rating", 1), ("to maximum mana", 1)], "Preserved Collarbone + Omen of Dextral Necromancy")

    def test_whittling(self):
        run = lambda strength, evasion: self.odds("Sapphire Ring", [("to maximum life", 2), ("to chaos resistance", 2)],
            [("to strength", strength), ("to evasion rating", evasion)], "Chaos Orb + Omen of Whittling", whittle=True)
        self.assertLess(run(1, 70), .06)    # one modifier of a lower level than the wanted ones: that one goes
        # With two, the planner does not know which is lowest and takes either as equally likely: wrong for one item,
        # in opposite directions for the two ways round.
        self.assertGreater(run(1, 11), .2)
        self.assertGreater(run(11, 1), .2)


def replace_blank(item):
    return Item(item.level, "NORMAL", (), item.jewel)


class Lords(unittest.TestCase):
    def test_abyss_lord_omens_skip_belts(self):
        """The omens say "Weapon or Jewellery"; a belt is neither."""
        for type_, weapon, works in (("Belt", False, False), ("Body Armour", False, False), ("Ring", False, True), ("Amulet", False, True), ("Bow", True, True)):
            p = Planner.__new__(Planner)
            p.info, p.good = {"type": type_, "weapon": weapon}, [Mod.__new__(Mod)]
            object.__setattr__(p.good[0], "tags", ("ulaman_mod",))
            with self.subTest(type_): self.assertEqual(p.lords(), ["ulaman_mod"] if works else [])


class Weights(unittest.TestCase):
    def test_read_page(self):
        text = 'x new ModsView({"normal":[{"Level":"60","DropChance":"500","str":"+(5<span>—</span>8)</span> to <b>Life</b><br>Second"},' \
               '{"Level":"1","DropChance":1,"str":"Other"}],"desecrated":[]}) y'
        rows = read_page(text)
        self.assertEqual(rows["Item", 60, key(["Second", "+(5-8) to Life"])], 500)
        self.assertIsNone(rows["Item", 1, key(["Other"])])
        self.assertEqual(read_page("nothing here"), {})


class Log(unittest.TestCase):
    def test_verdict(self):
        crafts = lambda used, n: [{"used": used, "expected": 100, "failed": False}] * n
        self.assertIn("Fits", verdict(crafts(110, 20)))
        self.assertIn("worse", verdict(crafts(200, 20)))
        self.assertIn("10 finished", verdict(crafts(150, 1)))


if __name__ == "__main__":
    unittest.main()
