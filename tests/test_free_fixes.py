import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.free_fixes import Finder, breaks_build, find, summary

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()


class FreeFixesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = find(XML)

    def test_steps_replay_to_the_reported_result(self):
        f = Finder(XML)
        for c in self.report.steps:
            self.assertTrue(f.apply_change(c), c.title)
            got, base = f.pob.equip(), f.base
            self.assertFalse(breaks_build(got, base), c.title)
            for k in ("dps", "ehp", "weakest_hit"):
                self.assertAlmostEqual(summary(got)[k], c.after[k], delta=1e-6 * c.after[k], msg=c.title)
            f.base = got
        self.assertEqual(summary(f.base), summary(self.report.after))

    def test_never_gives_up_unmeasured_effects(self):
        self.assertTrue(self.report.steps)
        for c in self.report.steps:
            self.assertFalse(c.doubts, c.title)
            self.assertFalse([l for l in c.losses if "two Companions" in l or "immunity" in l], c.title)

    def test_companion_rage_is_counted(self):
        f = Finder(XML)
        rage = next(g for g in f.pob.api.supports().current.values() if g.name == "Rage III")
        without = summary(f.stats(f.pob.api.without_support(rage.index)))["dps"]
        self.assertLess(without, 0.85 * summary(f.base)["dps"])


if __name__ == "__main__":
    unittest.main()
