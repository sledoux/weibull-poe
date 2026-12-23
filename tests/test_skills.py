import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.changes import Change
from engine.free_fixes import Finder, breaks_build, plain, workers
from engine.optimizers import skills

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()


class SkillsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Finder(XML)
        cls.s = skills.Search(cls.f)
        cls.group = {g["skill"].replace("Companion: ", ""): g for g in cls.s.groups}

    def supports(self, skill, *swaps):
        """Edit that replaces supports by name, given as (old, new) pairs."""
        g, swaps = self.group[skill], dict(swaps)
        options = {o["name"]: o for o in g["options"]}
        return self.s.edit(g, [options[swaps.get(c["name"], c["name"])] for c in g["current"]])

    def same(self, a, b):
        for x, y in zip(a[:2], b[:2]):
            self.assertEqual(x.keys(), y.keys())
            for k, v in y.items(): self.assertAlmostEqual(x[k], v, delta=1e-6 * max(1, abs(v)), msg=k)

    def test_trying_and_applying_agree_and_leave_the_build_unchanged(self):
        boar, dance = self.group["Diretusk Boar"], self.group["Ghost Dance"]
        beast = next(b["id"] for b in plain(skills.lua(self.f).beasts()) if b["name"] == "Giant Maw")
        curse = next(x for x in plain(skills.lua(self.f).skills()) if x["name"] == "Enfeeble")
        add = ("add", curse["id"], curse["level"], 0)
        for edits in (self.supports("Diretusk Boar", ("Minion Mastery", "Culling Strike II")),
                      (("gem", boar["group"], boar["id"], 20, 20),),
                      (("beast", boar["group"], boar["id"], beast),),
                      (add,), (("remove", dance["group"], dance["id"]), add)):
            with self.subTest(edits=edits[0][0], count=len(edits)):
                c = Change("skills", "", (edits,))
                tried, applied = self.f.try_change(c), self.f.together([c])
                for k in ("FightDPS", "TotalEHP", "SpiritUnreserved", "PhysicalMaximumHitTaken"):
                    self.assertAlmostEqual(tried[0][k], applied[0][k], delta=1e-6 * max(1, abs(applied[0][k])), msg=k)
                self.same(self.f.pob.equip(), self.f.base)

    def test_works_together_with_other_support_changes(self):
        g = self.group["Mighty Silverfist"]
        rage = next(o["id"] for o in g["options"] if o["name"] == "Bleed IV")
        index = 2 + [c["name"] for c in g["current"]].index("Rapid Attacks II")
        both = [Change("support", "", (g["group"], index, rage)),
                Change("skills", "", (self.supports("Diretusk Boar", ("Minion Mastery", "Culling Strike II")),))]
        self.assertGreater(self.f.together(both)[0]["FightDPS"], self.f.together(both[:1])[0]["FightDPS"])
        self.same(self.f.pob.equip(), self.f.base)

    def test_refuses_what_the_character_cannot_use(self):
        cleric = self.group["Skeletal Cleric"]
        for edits in ((("gem", cleric["group"], cleric["id"], 20, 20),),       # not enough Intelligence
                      (("gem", cleric["group"], "SomethingElse", 14, 20),)):   # that skill is not there
            c = Change("skills", "", (edits,))
            self.assertIsNone(self.f.together([c]))
            self.same(self.f.pob.equip(), self.f.base)
        self.assertTrue(breaks_build(self.f.try_change(Change("skills", "", ((("gem", cleric["group"], cleric["id"], 20, 20),),))), self.f.base))

    def test_legal_sets(self):
        g = self.group["Mighty Silverfist"]
        options = {o["name"]: o for o in g["options"]}
        self.assertTrue(self.s.legal(g, g["current"]))
        self.assertFalse(self.s.legal(g, [options["Rage I"], options["Rage III"]]))      # same family
        self.assertFalse(self.s.legal(g, [options["Romira's Requital"]]))                # the bear already uses it
        self.assertFalse(self.s.legal(g, g["current"] + [options["Heavy Swing"]]))       # a sixth socket
        have, self.s.attributes = self.s.attributes, [0, 0, 0]
        try: self.assertFalse(self.s.legal(g, [options[n] for n in ("Heavy Swing", "Bleed IV", "Rage III", "Brutality II", "Hulking Minions")]))
        finally: self.s.attributes = have

    def test_weaker_companions_are_a_doubt(self):
        frail = self.s.run([self.supports("Diretusk Boar", ("Meat Shield II", "Culling Strike II"))])[0]
        self.assertTrue(any("Boar" in w and "40% less" in w for w in self.s.warnings(frail)))
        self.assertEqual(self.s.warnings(self.s.base), [])

    def test_propose(self):
        with workers(XML) as pool:
            f = Finder(XML, pool=pool)
            found = skills.propose(f, {"only": ["Pain Offering"]})
            self.same(f.pob.equip(), f.base)
        self.assertEqual([p.score for p in found], sorted((p.score for p in found), reverse=True))
        self.assertTrue(all(p.cost.likely is None and p.how and p.after for p in found))
        socket = next(p for p in found if "Perfect Jeweller's Orb" in p.title)
        self.assertGreater(socket.after["dps"], socket.before["dps"])
        for p in found:
            if "Danse Macabre" in p.title: self.assertTrue(p.doubts)  # needs a second skeleton
            if "Dialla's Desire" in p.title: self.assertTrue(p.title.startswith("Lineage support"))
            if p.title.startswith(("Add ", "Replace ")): self.assertTrue(p.doubts)


if __name__ == "__main__":
    unittest.main()
