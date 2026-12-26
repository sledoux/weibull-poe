"""Run: .venv/Scripts/python -m unittest discover tests   (needs builds/SaneSpirit.xml)"""
import re, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.pob import Pob

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()
SLOTS = ["Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt"]


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pob = Pob()
        cls.player, cls.minion = cls.pob.load(XML)

    def same(self, got, want):
        self.assertEqual(got.keys(), want.keys())
        for k, v in want.items():
            if isinstance(v, float): self.assertAlmostEqual(got[k], v, delta=1e-6 * max(1, abs(v)), msg=k)
            else: self.assertEqual(got[k], v, k)

    def test_matches_export(self):
        for tag, got in (("PlayerStat", self.player), ("MinionStat", self.minion)):
            stats = dict(re.findall(rf'<{tag} stat="([^"]+)" value="([^"]+)"', XML.decode()))
            self.assertTrue(stats)
            for k, v in stats.items():
                if k == "ReqStr": continue  # PoB does not know gloves that ignore the weapon's Strength requirement, see api.lua
                if k in got or float(v):
                    self.assertAlmostEqual(got[k], float(v), delta=1e-6 * max(1, abs(float(v))), msg=k)

    def test_reequipping_same_item_changes_nothing(self):
        base = self.pob.equip()
        for changes in [{s: self.pob.item(s)} for s in SLOTS] + [{s: self.pob.item(s) for s in SLOTS}]:
            with self.subTest(slots=list(changes)):
                got = self.pob.equip(changes)
                self.same(got[0], base[0]); self.same(got[1], base[1]); self.assertFalse(got[2])

    def test_losing_giants_blood_drops_offhand(self):
        self.assertTrue(self.pob.equip({"Gloves": None})[2])

    def test_build_restored_after_swap_and_after_error(self):
        base = self.pob.equip()
        self.pob.equip({"Helmet": None, "Gloves": None})
        with self.assertRaises(Exception): self.pob.equip({"Boots": None, "Helmet": self.pob.item("Belt")})
        after = self.pob.equip()
        self.same(after[0], base[0]); self.same(after[1], base[1])


if __name__ == "__main__":
    unittest.main()
