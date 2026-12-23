import pickle, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import trade_links
from engine.changes import Change, Proposal
from engine.free_fixes import Finder, breaks_build, plain, summary, workers
from engine.optimizers import gear

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()
SLOTS = ["Boots", "Ring 2", "Belt"]


class GearTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = workers(XML)
        cls.f = Finder(XML, pool=cls.pool)
        cls.before = cls.f.pob.equip()
        cls.found = gear.propose(cls.f, {"slots": SLOTS, "enablers": False, "league": "Test League"})
        cls.after = cls.f.pob.equip()
        cls.g = gear.Gear(cls.f, {"slots": SLOTS})
        cls.g.screen()

    @classmethod
    def tearDownClass(cls):
        cls.pool.shutdown()

    def test_build_is_left_unchanged(self):
        for x, y in zip(self.before[:2], self.after[:2]):
            self.assertEqual(x.keys(), y.keys())
            for k, v in x.items():
                self.assertAlmostEqual(y[k], v, delta=1e-6 * max(1, abs(v)), msg=k)
        self.assertEqual(self.f.steps, [])

    def test_proposals_are_legal_and_reproducible(self):
        self.assertTrue(self.found)
        self.assertEqual([p.score for p in self.found], sorted((p.score for p in self.found), reverse=True))
        for p in self.found[:6]:
            with self.subTest(title=p.title):
                again = pickle.loads(pickle.dumps(p))
                new = self.f.together(again.changes)
                self.assertFalse(breaks_build(new, self.f.base))
                self.assertAlmostEqual(summary(new)["dps"], p.after["dps"], delta=1)
                self.assertEqual(summary(new)["weakest_hit"], p.after["weakest_hit"])
                self.assertTrue(p.links and p.how)
                self.assertIsNone(p.cost.likely)

    def test_rares_follow_the_affix_rules(self):
        level = self.g.lua.level()
        for ambition, (limit, _) in gear.AMBITION.items():
            for slot in SLOTS:
                for _, blank, affixes, _ in self.g.options_for(slot, ambition, self.g.weights):
                    self.assertLessEqual(len(affixes), limit)
                    for side in ("Prefix", "Suffix"):
                        self.assertLessEqual(sum(a["type"] == side for a in affixes), 3)
                    self.assertEqual(len({a["group"] for a in affixes}), len(affixes))
                    self.assertLessEqual(len({a["genesis"] for a in affixes if a.get("genesis")}), 1)
                    for a in affixes:
                        self.assertLessEqual(a["at"][ambition]["level"] * 0.8, level + 1)

    def test_affixes_belong_on_the_base(self):
        names = lambda slot: {l for c in self.g.kinds[slot] for a in c["affixes"] for l in a["tiers"][0]["lines"]}
        self.assertTrue(any("Movement Speed" in l for l in names("Boots")))
        self.assertFalse(any("Movement Speed" in l and "Minions" not in l for l in names("Ring 2")))

    def test_lost_resistance_and_unmet_requirements_are_illegal(self):
        g = self.g
        bare = {"Boots": "Rarity: RARE\nTarget\nDrakeskin Boots\nImplicits: 0\n+40 to maximum Life"}
        self.assertFalse(g.legal(g.measure([bare])[0], bare))
        heavy = {"Body Armour": "Rarity: RARE\nTarget\nSacramental Robe\nImplicits: 0"}
        r = g.measure([heavy])[0]
        self.assertIn(("Int", "Body Armour"), g.unmet(r, heavy))  # too much Intelligence for this character
        # gloves that let the character ignore the weapon's requirement
        self.assertNotIn(("Str", "Weapon 1"), g.unmet(g.base, {}))
        self.assertIn(("Str", "Weapon 1"), g.unmet(g.base, {"Gloves": "Rarity: RARE\nTarget\nRiveted Mitts\nImplicits: 0"}))

    def test_uniques_are_current_and_wearable(self):
        found = plain(self.g.lua.uniques("Belt"))
        self.assertIn("Headhunter", {u["name"] for u in found})
        self.assertTrue(all(u["type"] == "Belt" and "Selected Variant: 1\nVariant: Pre" not in u["text"] for u in found))
        raw = "\n".join(u["text"] for s in gear.SLOTS for u in plain(self.g.lua.uniques(s)))
        self.assertNotIn("No longer obtainable", raw)

    def test_boss_uniques_and_unread_lines_become_doubts(self):
        g = self.g
        u = next(u for s in gear.SLOTS for u in plain(g.lua.uniques(s)) if u.get("source"))
        g.unmeasured = {u["text"]: [("Something PoB has never seen", True)]}
        doubts = " ".join(g.unique_change(u).doubts)
        self.assertIn("may be rare and expensive", doubts)
        self.assertIn("PoB cannot read", doubts)
        self.assertEqual(g.part(u)[1][0], u["name"])

    def test_two_uniques_worth_more_together(self):
        """unique_pairs only reports combinations that beat their parts."""
        g = self.g
        for score, a, b, stats in g.unique_pairs(g.uniques(), []):
            self.assertGreater(score, max(0, a["score"]) * a["legal"] + max(0, b["score"]) * b["legal"])

    def test_enablers_are_measured_with_both_changes(self):
        g, f = self.g, self.f
        changes, synergy = [c for c in f.items() if c.kind == "rune"][:6], gear.SYNERGY
        unique = max((u for u in g.uniques() if u["legal"]), key=lambda u: u["score"])
        g.other_changes, gear.SYNERGY = lambda: changes, -1
        try:
            found = g.enablers([unique])
        finally:
            del g.other_changes
            gear.SYNERGY = synergy
        self.assertTrue(found)
        _, u, c, stats = found[0]
        both = f.together([Change("item", "", (u["slot"], u["text"])), c])
        self.assertAlmostEqual(summary(both)["dps"], summary(stats)["dps"], delta=1)

    def test_trade_links(self):
        for p in self.found[:6]:
            for link in p.links:
                self.assertTrue(link.startswith("https://www.pathofexile.com/trade2/search/poe2/Test%20League/"))
                query = trade_links.decode(link)
                for group in query["stats"]:
                    for f in group["filters"]:
                        self.assertIn(f["id"], self.g.stats_known)
        self.assertEqual(trade_links.stat_filter("1", "Adds 10 to 21 Cold Damage"), {"id": "explicit.stat_1", "value": {"min": 15.5}})
        self.assertEqual(trade_links.stat_filter("1", "+41% to Fire Resistance")["value"], {"min": 41})
        self.assertIsNone(trade_links.stat_filter("1", "35% reduced Attribute Requirements"))
        self.assertEqual(trade_links.decode(trade_links.unique("Headhunter", "Heavy Belt"))["name"], "Headhunter")


if __name__ == "__main__":
    unittest.main()
