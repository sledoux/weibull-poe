"""Prices the player looked up, and the searches they belong to."""
import sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.changes import Change, Cost, Proposal
from engine.pob import Pob
from engine.prices import FRESH, NONE, Seen, key, keys, read
from engine.pricing import fill_in
from engine.trade_links import Exact, decode, label, rare, unique


class Rates:
    price = staticmethod(lambda n: {"divine orb": 100.0, "exalted orb": 1.0, "chaos orb": 5.0}.get(n.lower()))
    to_exalted = staticmethod(lambda n, c="Divine Orb": None if Rates.price(c) is None else n * Rates.price(c))
    unique_price = staticmethod(lambda n, corrupted=False: 7.0)
    basis = staticmethod(lambda: "test")


class ReadingTest(unittest.TestCase):
    def test_typed(self):
        for text, want in (("3.8 div", (3.8, "div")), ("4", (4, "div")), (" 60 ex ", (60, "ex")), ("40 chaos", (2, "div")), ("1,200ex", (12, "div"))):
            self.assertEqual(read(text, Rates)[:2], want)
        for bad in ("cheap", "3 bananas", "hello " * 50):
            with self.assertRaises(ValueError): read(bad, Rates)

    def test_pasted_page(self):
        page = """Showing 31 results\nPrism of Belief\nDiamond\n+2 to Level of all Tamed Companion Skills\n~b/o 136 divine
            Asking Price:\n136\u00d7\nDivine Orb\nFee: 16,069\nseller#1 listed 2 minutes ago
            Asking Price:\n9,000\u00d7 Exalted Orb\nAsking Price:\n2\u00d7 Mirror of Kalandra"""
        self.assertEqual(read(page, Rates), (90, "div", 3))
        self.assertEqual(read("x\n~price 1.5 divine\n~b/o 30 exalted\n", Rates), (30, "ex", 2))
        self.assertEqual(read("Trade\nShowing 0 results\n", Rates), (None, "div", 0))


class SeenTest(unittest.TestCase):
    def test_a_price_expires_and_survives_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            now = [1e9]
            path = Path(folder) / "new" / "prices.json"
            Seen(path, lambda: now[0]).put("k", "x", 2, "div")
            seen = Seen(path, lambda: now[0])
            self.assertEqual(seen.price("k", Rates), 200)
            now[0] += FRESH * 86400
            self.assertIsNone(seen.price("k", Rates)); self.assertTrue(seen.entry("k")["old"])
            path.write_text("broken", "utf-8")
            self.assertEqual(Seen(path).all, {})

    def test_plans_use_them(self):
        a, b = unique("Prism", "Diamond"), rare("jewel", [], [])
        def cost(seen, links, low=0.0):
            p = Proposal("gear", "t", [Change("item", "", ("x", ""))], Cost(low, None, low), [], links)
            kept = fill_in([p], Rates, seen, {"Prism"})
            return p.cost.likely if kept else "gone"
        seen = Seen()
        self.assertIsNone(cost(seen, [a]))
        seen.put(key(a), "", 1.5)
        self.assertEqual(cost(seen, [a]), 150)
        self.assertEqual(cost(seen, [a], low=20.0), 170)      # finishing it comes on top
        self.assertIsNone(cost(seen, [a, b]))                 # every part needs a price
        seen.put(key(b), "", None)
        self.assertEqual(cost(seen, [a, b]), "gone")
        self.assertEqual(seen.price(key(b), Rates), NONE)

    def test_a_key_is_the_search_and_the_league(self):
        self.assertEqual(key(unique("A", "B", "X Y")), key(unique("A", "B", "X Y")))
        self.assertEqual(len({key(unique("A", "B", "X")), key(unique("A", "B", "Y")), key(unique("C", "B", "X"))}), 3)
        self.assertEqual(len(keys(Proposal("s", "no link", []))), 1)


class ExactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.exact = Exact(Pob(), "Test League")

    def ids(self, link): return [f["id"].split(".")[1] for s in decode(link)["stats"] for f in s["filters"]]

    def text(self, name, base, *lines): return "\n".join(["Rarity: UNIQUE", name, base, "Implicits: 0", *lines])

    def test_versions_are_searched_by_their_lines(self):
        two, three = (self.exact.link(self.text("Prism of Belief", "Diamond", f"+{n} to Level of all Companion Skills")) for n in (2, 3))
        self.assertNotEqual(key(two), key(three))
        self.assertEqual(decode(two)["stats"][1]["filters"][0]["value"], {"min": 2})
        crucible = self.exact.link(self.text("Flesh Crucible", "Diamond", "Mind Over Matter", "15% less Damage"))
        self.assertEqual(self.ids(crucible), ["stat_3831171903|10", "stat_1274947822"])
        nothing = self.exact.link(self.text("From Nothing", "Diamond", "Radius: Small", "Passives in Radius of Blackflame Covenant can be Allocated",
                                            "without being connected to your tree"))
        self.assertEqual(len(self.ids(nothing)), 1)
        self.assertEqual(label(two), "Prism of Belief")

    def test_megalomaniac_is_searched_by_its_passives(self):
        lines = ("Allocates Fortified Flask", "Allocates Marked for Sickness")
        want = [f"enchant.stat_2954116742|{n}" for n in (29875, 63830)]
        worn = "Rarity: UNIQUE\nMegalomaniac\nDiamond\nImplicits: 2\n" + "\n".join("{enchant}" + l for l in lines) + "\nCorrupted"
        for text in (self.text("Megalomaniac", "Diamond", *lines), worn):
            self.assertEqual([f["id"] for s in decode(self.exact.link(text))["stats"] for f in s["filters"]], want)

    def test_others(self):
        self.assertTrue({"Morior Invictus", "Mageblood", "Megalomaniac", "Voices"} <= set(self.exact.versions))
        self.assertNotIn("Kaom's Heart", self.exact.versions)
        jewel = self.exact.link("Rarity: RARE\nX\nSapphire\nImplicits: 0\nMinions deal 20% increased Damage")
        self.assertEqual(decode(jewel)["stats"][0]["filters"][0]["value"], {"min": 17})
        self.assertEqual(label(jewel), "a rare Sapphire")


if __name__ == "__main__":
    unittest.main()
