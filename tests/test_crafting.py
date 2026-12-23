"""Exact odds against the simulator, on a small made-up set of modifiers. Needs neither PoB nor a build."""
import random, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import crafting as c

N = 4000
MODS = [c.Mod(f"{side[0]}{family}{tier}", side, f"{side}{family}", 1 + 25 * tier, (f"{side}{family}",))
        for side in c.SIDES for family in range(6) for tier in range(1 + family % 3 + 1)]
GET = {m.id: m for m in MODS}
JUNK = c.Affix(GET["S00"])


def rare(*ids, level=80, **flags):
    return c.Item(level, "RARE", tuple(c.Affix(GET[i]) for i in ids), **flags)


class OddsTest(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(7)

    def agree(self, exact, trial):
        seen = sum(trial() for _ in range(N)) / N
        self.assertAlmostEqual(seen, exact, delta=4.5 * (max(exact * (1 - exact), 1e-4) / N) ** 0.5)

    def test_add(self):
        item, wanted = rare("P00", "P10", "S20"), {GET["S52"], GET["P31"], GET["P00"]}
        for model in c.MODELS:
            for side in (None, "Suffix"):
                for tier in (0, 2):
                    with self.subTest(model=model, side=side, tier=tier):
                        exact = c.chance_add(item, MODS, wanted, side=side, floor=c.FLOORS["exalt"][tier], model=model)
                        self.agree(exact, lambda: c.exalt(item, MODS, self.rng, tier, side=side, model=model).affixes[-1].mod in wanted)

    def test_add_two(self):
        item, wanted = rare("P00", "S20"), {GET["S52"], GET["P31"]}
        exact = c.chance_add_two(item, MODS, wanted)
        self.agree(exact, lambda: any(a.mod in wanted for a in c.exalt(item, MODS, self.rng, two=True).affixes))

    def test_reveal(self):
        item, liked = rare("P00", "S20"), {GET["S52"]: 3, GET["S51"]: 2, GET["S41"]: 1}
        for model in c.MODELS:
            exact = c.reveal_odds(item, MODS, liked.get, "Suffix", 0, model)
            self.assertEqual(set(exact), set(liked))
            for m in liked:
                with self.subTest(model=model, mod=m.id):
                    self.agree(exact[m], lambda: c.desecrate(item, MODS, self.rng, lambda x: liked.get(x, 0), side="Suffix", model=model).affixes[-1].mod is m)

    def test_remove(self):
        item = rare("P00", "P10", "P20", "S20", "S30")
        item = c.replace(item, affixes=(c.Affix(GET["P00"], fractured=True),) + item.affixes[1:] + (JUNK,))
        self.assertAlmostEqual(c.chance_remove(item, JUNK), 1 / 5)
        self.assertAlmostEqual(c.chance_remove(item, JUNK, "Suffix"), 1 / 3)
        self.assertEqual(c.chance_remove(item, item.affixes[0]), 0)
        self.agree(1 / 3, lambda: JUNK not in c.annul(item, self.rng, "Suffix").affixes)

    def test_essence_on_a_full_item_only_replaces_its_own_side(self):
        item, new = rare("P00", "P10", "P20", "S20", "S30", "S00"), GET["S52"]
        self.agree(1 / 3, lambda: JUNK not in c.essence(item, new, self.rng).affixes)

    def test_reforge(self):
        item = rare("P00", "P10", "P20", "S20", "S30", "S00")
        exact = c.odds(c.without(item, JUNK), MODS, "Suffix", c.FLOORS["forgemark"][1])[GET["S52"]]
        self.agree(exact, lambda: c.Affix(GET["S52"], fractured=True) in c.reforge(item, [JUNK], MODS, self.rng).affixes)

    def test_fracture(self):
        item = rare("P00", "P10", "S20", "S30")
        self.agree(1 / 4, lambda: c.fracture(item, self.rng).affixes[0].fractured)

    def test_repeats(self):
        self.assertEqual(c.attempts(0.25), 4)
        self.assertEqual(c.attempts(0.5, 0.75), 2)
        self.assertAlmostEqual(c.chance_within(0.5, 2), 0.75)
        self.assertEqual(c.attempts(0), float("inf"))


class RulesTest(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(1)

    def test_floor_keeps_the_best_tier_of_low_families(self):
        self.assertEqual({m.id for m in c.legal(MODS, 80, 50) if m.group == "Prefix0"}, {"P01"})
        self.assertEqual({m.id for m in c.legal(MODS, 80, 50) if m.group == "Prefix2"}, {"P22", "P23"} & set(GET))
        self.assertFalse([m for m in c.legal(MODS, 20) if m.level > 20])

    def test_full_path(self):
        item = c.Item(80)
        item = c.transmute(item, MODS, self.rng, 1)
        item = c.augment(item, MODS, self.rng, 1)
        self.assertEqual((item.count("Prefix"), item.count("Suffix")), (1, 1))
        item = c.regal(item, MODS, self.rng)
        while item.open(): item = c.exalt(item, MODS, self.rng)
        self.assertEqual(len({a.mod.group for a in item.affixes}), 6)
        self.assertEqual(len(c.alchemy(c.Item(80), MODS, self.rng).affixes), 4)
        with self.assertRaises(c.Illegal): c.exalt(item, MODS, self.rng)

    def test_refused(self):
        full, rng = rare("P00", "P10", "P20", "S20", "S30", "S00"), self.rng
        locked = c.fracture(full, rng)
        dark = c.replace(full, affixes=full.affixes[:-1] + (c.Affix(GET["S00"], desecrated=True),))
        made = c.replace(full, affixes=full.affixes[:-1] + (c.Affix(GET["S00"], crafted=True),))
        for what, call in {
            "corrupted": lambda: c.annul(c.replace(full, corrupted=True), rng),
            "second fracture": lambda: c.fracture(locked, rng),
            "too few to fracture": lambda: c.fracture(rare("P00", "P10", "S20"), rng),
            "mark after fracture": lambda: c.reforge(locked, [JUNK], MODS, rng),
            "mark a desecrated one": lambda: c.reforge(dark, [dark.affixes[-1]], MODS, rng),
            "plain mark on a high item": lambda: c.reforge(full, [JUNK], MODS, rng, 0),
            "second desecration": lambda: c.desecrate(dark, MODS, rng, lambda m: 0),
            "second crafted modifier": lambda: c.essence(made, GET["S52"], rng),
            "regal on rare": lambda: c.regal(full, MODS, rng),
        }.items():
            with self.subTest(what), self.assertRaises(c.Illegal): call()

    def test_whittling_takes_the_lowest(self):
        item = rare("P01", "P11", "S00")
        self.assertIs(c.lowest(item), item.affixes[2])
        self.assertIsNone(c.lowest(rare("P00", "S00")))
        self.assertNotIn(JUNK, [a for a in c.chaos(item, [m for m in MODS if m.group != "Suffix0"], self.rng, whittle=True).affixes])

    def test_vaal_corrupts(self):
        for _ in range(50):
            item, what = c.vaal(rare("P00", "S20"), MODS, [GET["S52"]], self.rng)
            self.assertTrue(item.corrupted)
            self.assertIn(what, c.CORRUPTIONS)


if __name__ == "__main__":
    unittest.main()
