"""Trying one item on, measuring modifiers, and planning a craft, on a made-up build."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.free_fixes import aim, score, summary, weights
from engine.trade_links import decode
from engine.workshop import Bench, tidy

BOOTS = """Item Class: Boots
Rarity: Rare
Beast Sole
Drakeskin Boots
--------
Quality: +5% (augmented)
Evasion Rating: 663 (augmented)
--------
Item Level: 82
--------
+126 to Evasion Rating (fractured)
35% increased Movement Speed
+42% to Lightning Resistance
Makes you whistle while you walk
--------
Note: ~b/o 10 divine"""


class Prices:
    league = "Standard"
    PRICES = {"Divine Orb": 300.0, "Orb of Transmutation": .2, "Greater Orb of Transmutation": .5, "Orb of Augmentation": .25, "Greater Orb of Augmentation": .5,
              "Regal Orb": 1, "Greater Regal Orb": 2, "Exalted Orb": 1, "Greater Exalted Orb": 6.5, "Chaos Orb": 12, "Orb of Annulment": 120, "Iron Rune": 2.0,
              "Greater Iron Rune": 9000.0}
    price = staticmethod(PRICES.get)


class AimTest(unittest.TestCase):
    def test_what_kills_you_moves_the_weights(self):
        self.assertEqual(weights("balanced"), ((.4, .3, .3), ""))
        self.assertEqual(aim("balanced"), "balanced")
        for death in ("one", "many"):
            (offence, ehp, hit), damage = weights(aim("balanced", death, "Fire"))
            self.assertAlmostEqual(offence + ehp + hit, 1); self.assertEqual(offence, .4); self.assertEqual(damage, "Fire")
            self.assertEqual(hit > ehp, death == "one")

    def test_the_damage_type_named_is_the_one_that_counts(self):
        def stats(fire, physical): return ({"FightDPS": 1, "TotalEHP": 1} | {h + "MaximumHitTaken": v for h, v in
                                           {"Physical": physical, "Fire": fire, "Cold": 9, "Lightning": 9, "Chaos": 9}.items()}, {})
        old, new = stats(5, 2), stats(8, 2)
        self.assertEqual(score(new, old, "balanced"), 0)  # not the weakest
        self.assertGreater(score(new, old, aim("balanced", "", "Fire")), 0)


class WorkshopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.bench = Bench((ROOT / "tests" / "data" / "bow.xml").read_bytes(), "balanced", None)

    def test_a_copied_item(self):
        before = summary(self.bench.f.pob.equip())
        got = self.bench.test(BOOTS, Prices)
        boots, = got["places"]
        self.assertTrue(boots["slot"].startswith("Boots"))
        self.assertEqual(got["unread"], ["Makes you whistle while you walk"])
        self.assertTrue(any("socket" in s for s in boots["steps"]))
        self.assertFalse(any("Greater Iron" in s for s in boots["steps"]))  # far too expensive to assume
        self.assertGreater(boots["after"]["ehp"], boots["as_is"]["ehp"])
        self.assertEqual(summary(self.bench.f.pob.equip()), before)          # the build is as it was
        self.assertEqual(self.bench.f.steps, [])

    def test_rings_are_tried_in_both_places(self):
        ring = "Rarity: Rare\nX\nSapphire Ring\n--------\nItem Level: 80\n--------\n+100 to maximum Life"
        self.assertEqual({p["slot"][:6] for p in self.bench.test(ring, Prices)["places"]}, {"Ring 1", "Ring 2"})

    def test_nonsense_is_explained(self):
        for text in ("hello", "Rarity: Rare\nX\nNo Such Boots", "x" * 9000, "Rarity: Currency\nChaos Orb"):
            with self.assertRaises(ValueError): self.bench.test(text, Prices)
        self.assertNotIn("Asking Price: 3", tidy("Rarity: Rare\nAsking Price: 3"))

    def test_the_games_own_layout(self):
        game = ("Item Class: Boots\r\nRarity: Rare\r\nKraken Stride\r\nDrakeskin Boots\r\n--------\r\nQuality: +20% (augmented)\r\n--------\r\nRequirements:\r\n"
                "Level: 75\r\nDex: 117\r\n--------\r\nItem Level: 82\r\n--------\r\n{ Prefix Modifier \"X\" (Tier: 2) }\r\n+110(100-119) to maximum Life\r\n")
        plain = "Rarity: Rare\nKraken Stride\nDrakeskin Boots\nItem Level: 82\n+110 to maximum Life"
        a, b = self.bench.test(game), self.bench.test(plain)
        self.assertEqual(a["unread"], [])
        self.assertEqual(a["places"][0]["after"], b["places"][0]["after"])
        for text, why in ((game + game, "more than one"), (game + "Unidentified", "unidentified")):
            with self.assertRaisesRegex(ValueError, why): self.bench.test(text)

    def test_flavour_text_is_not_a_modifier(self):
        got = self.bench.gear.unread("Rarity: Unique\nMegalomaniac\nDiamond\n--------\nAllocates Fortified Flask (enchant)\n--------\nAnything a poet wrote\n--------\nCorrupted")
        self.assertEqual(list(got.values()), [])

    def test_gloves_that_ignore_a_weapons_strength(self):
        club = "Rarity: RARE\nX\nTotemic Greatclub\nItem Level: 82\nImplicits: 0\n+900 Strength Requirement"
        gloves = "Rarity: UNIQUE\nTreefingers\nRiveted Mitts\nImplicits: 0\n{}Giant's Blood"
        need = [self.bench.f.pob.equip({"Weapon 1": club, "Weapon 2": None, "Gloves": gloves.format(line)})[0].get("ReqStr", 0)
                for line in ("", "Ignore Strength Requirements of main hand Weapon\n")]
        self.assertGreater(need[0], 900); self.assertLess(need[1], 300)

    def test_modifiers_and_a_craft(self):
        got = self.bench.modifiers("Boots", "Drakeskin Boots")
        self.assertEqual(got["base"], "Drakeskin Boots"); self.assertIn("Drakeskin Boots", got["bases"])
        by = {m["text"]: m for m in got["modifiers"]}
        find = lambda part: next(m for t, m in by.items() if part in t and m["special"] is None)
        self.assertGreater(find("to maximum Life")["score"], 0)
        fire, cold = find("to Fire Resistance"), find("to Cold Resistance")  # one list each, though alike
        self.assertTrue(all("Fire" in t["text"] for t in fire["tiers"]))
        life = find("to maximum Life")["tiers"]
        self.assertEqual([t["level"] for t in life], sorted((t["level"] for t in life), reverse=True))

        c, item, link = self.bench.plan("Boots", "Drakeskin Boots", 82, [(life[2]["id"], True), (fire["tiers"][3]["id"], False), (cold["tiers"][3]["id"], False)], 2, Prices)
        self.assertGreater(c.average, 0); self.assertTrue(c.visits)
        self.assertEqual(len(c.wants[0].mods), 3)                    # the tier picked and the two above it
        self.assertEqual(len(decode(link)["stats"][0]["filters"]), 2)  # two are enough
        self.assertNotIn("ilvl", decode(link)["filters"]["type_filters"]["filters"])
        self.assertGreater(item["after"]["ehp"], 0)

    def test_impossible_wishes(self):
        got = {m["text"]: m for m in self.bench.modifiers("Boots", "Drakeskin Boots")["modifiers"]}
        top = lambda side: [m for m in got.values() if m["side"] == side and m["special"] is None]
        plan = lambda ids: self.bench.plan("Boots", "Drakeskin Boots", 82, [(i, True) for i in ids], None, Prices)
        with self.assertRaisesRegex(ValueError, "room for 3"): plan([m["tiers"][0]["id"] for m in top("Suffix")[:4]])
        life = next(m for t, m in got.items() if "to maximum Life" in t and len(m["tiers"]) > 1)["tiers"]
        with self.assertRaisesRegex(ValueError, "only one of its kind"): plan([life[0]["id"], life[1]["id"]])
        with self.assertRaisesRegex(ValueError, "cannot be on this base"): plan(["nothing"])
        with self.assertRaisesRegex(ValueError, "does not fit"): self.bench.modifiers("Boots", "Sapphire Ring")
        with self.assertRaisesRegex(ValueError, "slots"): self.bench.modifiers("Hat", None)


if __name__ == "__main__":
    unittest.main()
