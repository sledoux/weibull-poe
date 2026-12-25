"""Uses only the made-up builds in tests/data (scripts/make_fixtures.py)."""
import base64, sys, tempfile, unittest, zlib
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "scripts"))
from collect import save
from engine.compare import Build, Loaded, anoints, balance, common, compare, decode, helper, jewels, read
from engine.free_fixes import Finder, summary

DATA = ROOT / "tests" / "data"
xml = lambda name: (DATA / f"{name}.xml").read_bytes()
code = lambda x, level=-1: base64.urlsafe_b64encode(zlib.compress(x, level)).decode()


class ReadingTest(unittest.TestCase):
    def test_codes_are_found_in_any_text(self):
        a, b = xml("bow"), xml("dot")
        self.assertEqual(decode(f"look: {code(a)}\nand {code(b)} and again {code(a)}"), [a, b])
        self.assertEqual(decode(a.decode()), [a])
        for level in (1, 3, 6, 9): self.assertEqual(decode(code(a, level)), [a])

    def test_other_text_is_ignored(self):
        for text in ("", "my password", "eN" + "A" * 900, code(b"<PathOfBuilding>" + bytes(range(256)) * 20), code(xml("bow"))[:900]):
            self.assertEqual(decode(text), [])

    def test_collected_files_are_read_back_once(self):
        with tempfile.TemporaryDirectory() as d:
            path = save(xml("bow"), d)
            self.assertTrue(path.name.startswith("Deadeye-90-"))
            self.assertIsNone(save(xml("bow"), d))
            (Path(d) / "copy.txt").write_text(code(xml("bow")))
            self.assertEqual([x for _, x in read([d])], [xml("bow")])


class WhatIsComparedTest(unittest.TestCase):
    """Jewels, anoints and beasts, on descriptions written by hand."""
    @staticmethod
    def build(skill, supports=(), jewels=(), amulet=None):
        return Build("b", {"skills": [{"name": skill, "main": True, "supports": list(supports)}], "jewels": list(jewels), "nodes": [],
                           "items": {"Amulet": {"raw": amulet, "rarity": "RARE", "name": "A"}} if amulet else {}}, None, None)

    def test_the_beast_does_not_make_it_another_build(self):
        a, b = self.build("Companion: Boar"), self.build("Companion: Ape", ["Rage"])
        self.assertEqual(a.family, b.family)
        self.assertEqual(b.supports("Companion: Boar"), {"Rage"})
        self.assertNotEqual(self.build("Spark").family, self.build("Arc").family)

    def test_jewels_are_tried_in_every_socket_of_the_player(self):
        jewel = lambda name, rarity="RARE", radius=False, socket=9: {"socket": socket, "name": name, "base": "Ruby", "rarity": rarity,
                                                                     "radius": radius, "raw": name, "lines": [name]}
        mine = self.build("Spark", jewels=[jewel("Old", socket=1), {"socket": 2, "name": False}])
        other = self.build("Spark", jewels=[jewel("New"), jewel("Prism", "UNIQUE"), jewel("Around", radius=True)])
        found = jewels(mine, [other, other])
        self.assertEqual({i.change.args for i in found}, {("Jewel 1", "New"), ("Jewel 2", "New"), ("Jewel 1", "Prism"), ("Jewel 2", "Prism")})
        self.assertEqual({len(i.users) for i in found}, {2})
        self.assertEqual({i.change.title for i in found if i.change.args[1] == "Prism"},
                         {"Jewel in place of Old: Prism", "Jewel in your empty socket: Prism"})
        self.assertEqual(jewels(other, [other])[0].change.args[1], "New")  # a unique that is worn already is not suggested

    def test_anoints_go_on_the_amulet_the_player_wears(self):
        amulet = "Rarity: RARE\nMine\n{enchant}Allocates %s\n+3 to Level"
        mine, other = self.build("Spark", amulet=amulet % "Old One"), self.build("Spark", amulet="Theirs\nAllocates New One\n+9 to Level")
        [idea] = anoints(mine, [other])
        self.assertEqual(idea.change.args, ("Amulet", amulet % "New One"))
        self.assertEqual(anoints(mine, [mine, self.build("Spark")]), [])
        self.assertEqual(anoints(self.build("Spark"), [other]), [])


class CompareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.others = [(n, xml(n)) for n in ("spark-offence", "spark-defence", "bow")]
        cls.c = compare(xml("spark-mine"), cls.others, goal="balanced", parry_every=None)
        cls.by = {b.name: b for b in cls.c.others}

    def test_measures_match_a_plain_calculation(self):
        self.assertEqual(self.c.failed, [])
        for b, name in [(self.c.mine, "spark-mine"), (self.by["spark-offence"], "spark-offence")]:
            want = summary(Finder(xml(name), parry_every=None).base)
            for k in ("dps", "ehp", "weakest_hit"): self.assertAlmostEqual(b.stats[k], want[k], delta=1e-6 * want[k])

    def test_only_builds_with_the_same_skill_set_the_balance(self):
        self.assertEqual({b.name for b in self.c.alike}, {"spark-offence", "spark-defence"})
        self.assertEqual(self.by["bow"].skill, "Lightning Arrow")

    def test_balance_points_at_the_weaker_side(self):
        off, dfn, mine = self.by["spark-offence"], self.by["spark-defence"], self.c.mine
        self.assertEqual(balance(mine, [off])[2], "offense")
        self.assertEqual(balance(mine, [dfn])[2], "defense")
        self.assertEqual(balance(mine, [mine])[2], "balanced")

    def test_what_each_does_better_is_found(self):
        def idea(name): return next(i for i in self.c.ideas if i.change.title.startswith(name) and i.users[0].name.startswith("spark"))
        wand, body = idea("Weapon 1"), idea("Body Armour")
        self.assertEqual([b.name for b in wand.users], ["spark-offence"])
        self.assertEqual([b.name for b in body.users], ["spark-defence"])
        self.assertGreater(wand.after["dps"], self.c.mine.stats["dps"])
        self.assertGreater(body.after["ehp"], self.c.mine.stats["ehp"])
        self.assertTrue([i for i in self.c.ideas if i.kind == "passive" and self.by["spark-defence"] in i.users])

    def test_ideas_hold_up_when_applied(self):
        for i in self.c.ideas:
            with self.subTest(i.change.title):
                f = Finder(xml("spark-mine"), parry_every=None)
                self.assertIsNot(f.apply_change(i.change), False)
                got = summary(f.pob.equip())
                for k in ("dps", "ehp", "weakest_hit"): self.assertAlmostEqual(got[k], i.after[k], delta=1e-4 * i.after[k])

    def test_what_others_share(self):
        names = dict(common(self.c.mine, self.c.alike, lambda b: b.notables()))
        self.assertEqual(names["Melding"], 1)
        self.assertNotIn("Pure Energy", names)  # the player has it

    def test_every_build_faces_the_same_enemy(self):
        f = Loaded(xml("bow"), "balanced", None, {"enemyIsBoss": "None"})
        self.assertEqual(dict(helper(f.pob).enemy()), {"enemyIsBoss": "None"})

    def test_a_broken_build_does_not_stop_the_rest(self):
        c = compare(xml("spark-mine"), [("bad", b"<PathOfBuilding2><Build"), ("good", xml("spark-offence"))], "balanced", None)
        self.assertEqual([b.name for b in c.failed], ["bad"])
        self.assertEqual([b.name for b in c.others], ["good"])

    def test_no_verdict_from_other_skills(self):
        c = compare(xml("spark-mine"), [("bow", xml("bow"))], None, None)
        self.assertEqual((c.alike, c.offence, c.defence, c.goal), ([], None, None, "balanced"))

    def test_trade_offs_are_marked(self):
        for i in self.c.ideas:
            worst = min(i.after[k] / self.c.mine.stats[k] for k in ("dps", "ehp", "weakest_hit"))
            self.assertEqual(any(x.startswith("costs ") for x in i.issues), worst < 0.9, i.change.title)


if __name__ == "__main__":
    unittest.main()
