import re, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.free_fixes import Finder, plain

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()
NEVER = 1e9


class FightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.usual, cls.never, cls.always = Finder(XML), Finder(XML, parry_every=NEVER), Finder(XML, parry_every=0.1)
        cls.opener = Finder(XML, parry_every=None)

    def details(self, f):
        d = plain(f.pob.api.fight_details())
        d["up"] = {e["name"]: e["uptime"] for e in d["effects"]}
        return d

    def swap(self, f, skill, old, new):
        """Details with one support replaced, then put back."""
        g = next(s for s in plain(f.pob.api.supports()) if s["skill"] == skill)
        index = next(c["index"] for c in g["current"] if c["name"] == old)
        ids = {o["name"]: o["id"] for o in g["options"]}
        f.pob.api.apply_support(g["group"], index, ids[new])
        try: return self.details(f)
        finally: f.pob.api.apply_support(g["group"], index, ids[old])

    def test_every_companion_counts_and_effects_come_from_the_build(self):
        d = self.details(self.usual)
        self.assertEqual({a["name"] for a in d["allies"] if a["dps"]}, {"Wild Bear Spirit", "Diretusk Boar", "Mighty Silverfist"})
        self.assertGreater(d["up"]["Bleeding"], 0.9)      # the boar
        self.assertEqual(d["up"]["Electrocuted"], 0)
        self.assertEqual(d["up"]["Critically Weak"], 1)   # Malice

    def test_parry_multiplies_hits_only(self):
        with_, without = self.details(self.always), self.details(self.never)
        dots = lambda d: sum(max(a[k] for a in d["allies"]) for k in ("bleed", "poison", "ignite"))
        hits = lambda d: sum(a["dps"] for a in d["allies"]) / (1 + d["parry"]["more"])
        # never parrying also means never marking, so Shock differs; it scales hits and dots alike
        self.assertAlmostEqual(dots(with_) / hits(with_), dots(without) / hits(without), delta=0.001)
        # enemy effects (stun, shock) nudge both, so compare the ratio rather than the totals
        want = (hits(with_) * (1 + with_["parry"]["more"]) + dots(with_)) / (hits(without) + dots(without))
        self.assertAlmostEqual(with_["dps"] / without["dps"], want, delta=0.05 * want)

    def test_rage_support_gives_only_its_own_companion_rage(self):
        d = self.swap(self.usual, "Companion: Mighty Silverfist", "Rage III", "Bleed III")
        rage = {a["name"]: a.get("rage") for a in d["allies"]}
        self.assertFalse(rage["Mighty Silverfist"]); self.assertEqual(rage["Wild Bear Spirit"], 30)

    def test_second_bleed_does_not_add_to_the_first(self):
        base = self.details(self.never)
        d = self.swap(self.never, "Companion: Mighty Silverfist", "Rapid Attacks II", "Bleed III")
        by = {a["name"]: a for a in d["allies"]}
        self.assertGreater(by["Mighty Silverfist"]["bleed"], by["Diretusk Boar"]["bleed"])
        lost_hits = (sum(a["dps"] for a in base["allies"]) - sum(a["dps"] for a in d["allies"])) / (1 + d["parry"]["more"])
        gained = by["Mighty Silverfist"]["bleed"] - by["Diretusk Boar"]["bleed"]
        self.assertAlmostEqual(d["dps"] - base["dps"], gained - lost_hits, delta=0.03 * base["dps"])

    def test_opener_ramps_up_from_nothing(self):
        d, long_ = self.details(self.opener), self.details(self.always)
        self.assertEqual(d["parry"]["uptime"], 1)
        self.assertAlmostEqual(d["opener"], d["parry"]["seconds"])
        rage = {a["name"]: a.get("averageRage") for a in d["allies"]}
        by = {a["name"]: a for a in d["allies"]}
        silver = by["Mighty Silverfist"]
        self.assertAlmostEqual(rage["Mighty Silverfist"], silver["ragePerSecond"] * d["opener"] / 2, delta=1e-6)
        self.assertGreater(rage["Wild Bear Spirit"], rage["Mighty Silverfist"])
        self.assertLess(d["up"]["Bleeding"], long_["up"]["Bleeding"])
        self.assertLess(d["dps"], long_["dps"])

    def test_shorter_parried_debuff_costs_opener_damage(self):
        f, before = self.opener, self.details(self.opener)
        found = [(int(m[1]), n.id) for n in f.pob.lua.eval("build.spec.allocNodes").values() for l in (n.sd or {}).values()
                 for m in [re.match(r"(\d+)% increased Parried Debuff Duration", l)] if m]
        percent, node = max(found)
        shorter = percent / 100 / (before["opener"] / 2 / 1.35)  # 2s base; Prolonged Duration II is 35% more
        bonus = before["parry"]["more"] / (1 + before["parry"]["more"])
        without = f.stats(f.pob.api.without_node(node))[0]["FightDPS"]
        self.assertAlmostEqual(1 - without / before["dps"], shorter * bonus, delta=0.01)
        self.assertLess(without, before["dps"])

    def test_bleed_is_worth_less_in_the_opener(self):
        gain = lambda f: self.swap(f, "Companion: Mighty Silverfist", "Rapid Attacks II", "Bleed III")["dps"] / self.details(f)["dps"]
        self.assertLess(gain(self.opener), gain(self.never))

    def test_what_ifs_leave_the_build_unchanged(self):
        before = self.usual.pob.equip()[0]["FightDPS"]
        self.usual.pob.equip({"Weapon 1": None}); self.usual.pob.api.fight_uncounted()
        self.assertAlmostEqual(self.usual.pob.equip()[0]["FightDPS"], before, delta=1e-6 * before)


if __name__ == "__main__":
    unittest.main()
