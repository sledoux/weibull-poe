"""Advice for kinds of character that differ most: minions, a slow slam, fast melee, a crossbow. Uses only the made-up builds in tests/data."""
import json, sys, tempfile, time, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import patch, report, weights
from engine.advisor import hopeful
from engine.changes import Change, Proposal
from engine.compare import measure, prepare
from engine.free_fixes import WORKERS, Finder, workers
from engine.optimizers.skills import Search
from engine.workshop import Bench

xml = lambda name: (ROOT / "tests" / "data" / f"{name}.xml").read_bytes()
FLAT = "Rarity: RARE\nTest\nTwo-Stone Ring\nImplicits: 0\n+{} to maximum Life"


class HelpersTest(unittest.TestCase):
    def test_helpers_go_back_when_another_plan_is_tried(self):
        x = xml("slam")
        with workers(x) as pool:
            f = Finder(x, pool=pool)
            start = f.pob.api.save()
            ring, other, amount = (Change("item", "", (s, FLAT.format(n))) for s, n in (("Ring 1", 150), ("Ring 2", 90), ("Ring 2", 40)))
            f.apply_change(ring); f.apply_change(other)
            f.try_all([amount] * 8 * WORKERS)            # every helper now wears both rings
            f.pob.api.restore(start); f.steps.clear()    # the advisor starts its next plan
            want = f.try_change(amount)[0]["Life"]
            self.assertEqual({r[0]["Life"] for r in f.try_all([amount] * 8 * WORKERS)}, {want})
            f.apply_change(other)                        # and takes another first step
            want = f.try_change(ring)[0]["Life"]
            self.assertEqual({r[0]["Life"] for r in f.try_all([ring] * 8 * WORKERS)}, {want})


class MinionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = report.build(measure("you", xml("minion"), "balanced", 8.0, {}))
        cls.bench = Bench(xml("minion"), "balanced", 8.0)

    def test_the_player_is_told_what_is_counted_and_what_spirit_is_left(self):
        found = {m["name"]: m for m in self.card["minions"]}
        self.assertEqual(set(found), {"Skeletal Arsonist", "Skeletal Sniper"})
        self.assertEqual({m["count"] for m in found.values()}, {1})
        self.assertTrue(all(m["more"] >= 1 for m in found.values()))

    def test_spirit_is_pointed_out(self):
        r = report.modifiers(self.bench.modifiers("Weapon 1"))
        first = r["modifiers"][0]
        self.assertGreater(first["spirit"], 0, first["text"])
        self.assertIn("Spirit", first["text"])
        self.assertTrue(first["useful"])

    def test_an_empty_place_gets_a_base_the_character_can_use(self):
        r = self.bench.modifiers("Weapon 2")
        need = next(n for n in self.bench.gear.names("Weapon 2").values() if n["name"] == r["base"])["needs"]
        for a in ("Str", "Dex", "Int"): self.assertLessEqual(need[a], self.bench.f.base[0][a])

    def test_supports_that_need_kills_are_left_out(self):
        names = {o["name"] for g in Search(self.bench.f).groups for o in g["options"]}
        self.assertNotIn("Bone Shrapnel", names)
        self.assertGreater(len(names), 20)


class MeleeTest(unittest.TestCase):
    def test_a_skill_that_must_be_charged_up_does_not_become_the_main_one(self):
        self.assertFalse(prepare(xml("slam"))[2])

    def test_rage_from_a_skill_that_is_not_the_main_one_is_a_judgement_call(self):
        s = Search(Finder(xml("slam")))
        for g in s.groups:
            rage = next(o for o in g["options"] if o["name"] == "Rage I")
            self.assertEqual(any("only lasts while" in d for d in s.set_doubts(g, [rage], {})), g["skill"] == "Hammer of the Gods", g["skill"])

    def test_two_handed_weapons_leave_no_off_hand(self):
        for name in ("slam", "quarterstaff", "crossbow"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "both hands"):
                Bench(xml(name), "balanced", 8.0).modifiers("Weapon 2")

    def test_a_bow_still_takes_a_quiver(self):
        self.assertIn("Quiver", Bench(xml("bow"), "balanced", 8.0).modifiers("Weapon 2")["base"])

    def test_best_cases_do_not_come_first(self):
        sure, best_case = Proposal("skills", "a", []), Proposal("skills", "b", [], doubts=["PoB assumes the condition of X is always met"])
        self.assertEqual([p.title for p in sorted([best_case, sure], key=hopeful)], ["a", "b"])


class PatchTest(unittest.TestCase):
    PAGE = '<a href="/us/Version_{}">Version {}</a> <a href="/us/Version_1.0.0C">Version 1.0.0C</a>'

    def test_versions_are_put_in_order(self):
        v = ["1.0.0", "1.0.0C", "1.0.1", "1.0.1b", "1.0.10", "1.1.0"]
        self.assertEqual(sorted(reversed(v), key=patch.order), v)

    def test_a_new_patch_is_noticed_and_old_odds_are_fetched_again(self):
        with tempfile.TemporaryDirectory() as d:
            say = lambda v: lambda page: self.PAGE.format(v, v)
            self.assertIsNone(patch.warning(d, say(patch.CHECKED)))
            self.assertEqual(weights.patched(d), 0)
            self.assertIsNone(patch.warning(d, say("9.9.9")))      # looked at less than a day ago
            f = Path(d) / "patch.json"
            f.write_text(json.dumps(json.loads(f.read_text()) | {"at": 0}))
            (Path(d) / "weights-Rings.json").write_text(json.dumps({"at": time.time() - 60, "rows": []}))
            self.assertIn("9.9.9", patch.warning(d, say("9.9.9")))
            asked = []
            weights.page("Rings", d, lambda n: asked.append(n) or "")
            weights.page("Rings", d, lambda n: asked.append(n) or "")
            self.assertEqual(asked, ["Rings"])                     # once, not every time

    def test_offline_or_a_changed_page_says_nothing(self):
        def offline(page): raise OSError
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(patch.warning(d, offline))
            self.assertIsNone(patch.warning(d, lambda page: "<html>"))


if __name__ == "__main__":
    unittest.main()
