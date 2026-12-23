import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.changes import Change, Proposal
from engine.free_fixes import Finder, plain, workers

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()
JEWEL = """Rarity: RARE
Test Jewel
Emerald
Implicits: 0
Minions deal 15% increased Damage
Companions deal 15% increased Damage"""


class ChangesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Finder(XML)
        f = cls.f
        g = next(s for s in plain(f.pob.api.supports()) if "Boar" in s["skill"])
        support = next(o["id"] for o in g["options"] if o["name"] == "Hulking Minions")
        index = next(c["index"] for c in g["current"] if c["name"] == "Minion Mastery")
        cls.support = Change("support", "", (g["group"], index, support))
        cls.rune = next(c for c in f.items() if c.args[2] == "Greater Tempered Rune")
        cls.helmet = Change("item", "", ("Helmet", f.pob.item("Helmet")))
        slot = next(k for k, v in f.pob.lua.eval("build.itemsTab.slots").items() if str(k).startswith("Jewel ") and v.nodeId and f.pob.lua.eval("build.spec.allocNodes")[v.nodeId])
        cls.jewel = Change("item", "", (slot, JEWEL))
        adds = plain(f.pob.api.additions(1))
        cls.passive = next(c for c in f.passives([(0, a) for a in adds[:5]]))

    def same(self, a, b):
        for x, y in zip(a[:2], b[:2]):
            self.assertEqual(x.keys(), y.keys())
            for k, v in y.items():
                if isinstance(v, float): self.assertAlmostEqual(x[k], v, delta=1e-6 * max(1, abs(v)), msg=k)
                else: self.assertEqual(x[k], v, k)

    def test_build_is_put_back_after_any_combination(self):
        base = self.f.pob.equip()
        for changes in ([self.support], [self.rune], [self.helmet], [self.jewel], [self.passive],
                        [self.jewel, self.support, self.passive, self.rune, self.helmet]):
            with self.subTest(kinds=[c.kind for c in changes]):
                self.assertIsNotNone(self.f.together(changes))
                self.same(self.f.pob.equip(), base)
                self.assertEqual(self.f.steps, [])

    def test_trying_and_applying_agree(self):
        for c in (self.support, self.rune, self.helmet, self.jewel):
            with self.subTest(kind=c.kind):
                self.assertAlmostEqual(self.f.try_change(c)[0]["FightDPS"], self.f.together([c])[0]["FightDPS"], delta=1)

    def test_workers_agree_with_the_main_process(self):
        with workers(XML) as pool:
            f = Finder(XML, pool=pool)
            f.apply_change(self.support); f.base = f.pob.equip()
            got = f.try_all([self.rune] * 40)
            for r in got: self.assertAlmostEqual(r[0]["FightDPS"], f.try_change(self.rune)[0]["FightDPS"], delta=1)

    def test_judge_scores_combined_proposals(self):
        kept = self.f.judge([Proposal("test", "two together", [self.support, self.rune])])
        self.assertEqual(len(kept), 1)
        self.assertGreater(kept[0].after["dps"], kept[0].before["dps"])


if __name__ == "__main__":
    unittest.main()
