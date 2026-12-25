import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.advisor import CHECKS, WHOLE, choose, clash, displaced, places, to_check
from engine.changes import Change, Cost, Proposal
from engine.free_fixes import Finder, workers
from engine.pricing import fill_in
from engine.trade_links import rare, unique

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()


def offer(title, change, price, **more):
    return Proposal("test", title, [change], Cost(price or 0, price, price or 0), **more)


class AdvisorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with workers(XML) as pool:
            f = cls.f = Finder(XML, pool=pool)
            runes = f.rate([c for c in f.items() if c.kind == "rune" and c.args[0] == "Weapon 1"])
            cls.good, cls.other = runes[0], runes[1]                 # the same socket
            cls.support = f.rate([c for c in f.supports() if not c.doubts])[0]
        f.pool = None

    def titles(self, plan):
        return [p.title for p in plan.steps]

    def test_budget_is_respected_and_more_money_is_never_worse(self):
        offers = [offer("rune", self.good, 10), offer("support", self.support, 50)]
        plans = choose(self.f, offers, [0, 20, 100])
        self.assertEqual([self.titles(p) for p in plans[:2]], [[], ["rune"]])
        self.assertEqual(set(self.titles(plans[2])), {"rune", "support"})
        for p in plans: self.assertLessEqual(p.spent, p.budget)
        self.assertEqual([p.score for p in plans], sorted(p.score for p in plans))

    def test_never_buys_two_things_for_one_place(self):
        a, b = offer("best", self.good, 1), offer("next best", self.other, 1)
        self.assertTrue(clash(places(a), places(b)))
        self.assertEqual(len(choose(self.f, [a, b], [100])[0].steps), 1)
        whole = Proposal("test", "new weapon", [Change("item", "", ("Weapon 1", ""))])
        self.assertTrue(clash(places(whole), places(a)))
        self.assertFalse(clash(places(whole), places(offer("", self.support, 1))))

    def test_doubtful_and_unpriced_are_never_picked(self):
        offers = [offer("doubt", self.good, 1, doubts=["?"]), offer("unpriced", self.support, None)]
        self.assertEqual(choose(self.f, offers, [100])[0].steps, [])

    def test_unlikely_crafts_count_for_less(self):
        safe, gamble = offer("safe", self.other, 1), offer("gamble", self.good, 1, chance=0.05)
        self.assertEqual(self.titles(choose(self.f, [safe, gamble], [1])[0]), ["safe"])
        self.assertEqual(choose(self.f, [gamble], [1])[0].steps, [])

    def test_prices_come_from_the_shopping_list(self):
        listed = {"greater rune": 3.0, "uncut skill gem (level 20)": 1000.0, "uncut support gem (level 3)": 5.0, "uul's hug": 9.0}
        class Fake:
            price = staticmethod(lambda n: listed.get(n.lower()))
            unique_price = staticmethod(lambda n, corrupted=False: 90.0 if n == "Kaom's Heart" else None)
            basis = staticmethod(lambda: "test")
        def cost(change, how, source="skills", links=()):
            p = Proposal(source, "", [change], Cost(likely=None), how, list(links)); fill_in([p], Fake, versions={"Prism"}); return p.cost.likely
        edit = Change("skills", "", ((("supports", 1, "x", ()),),))
        self.assertEqual(cost(Change("rune", "", ("Helmet", 0, "Greater Rune")), []), 3)
        self.assertIsNone(cost(Change("rune", "", ("Helmet", 0, "Unlisted Rune")), []))
        self.assertEqual(cost(edit, ['Buy the Lineage Support "Uul\'s Hug" (rare drop)', "Get Rage III: engrave it from an Uncut Support Gem (tier 3 support) or buy it"]), 14)
        self.assertEqual(cost(edit, ["Use an Uncut Skill Gem (Level 20) on Boar"]), 1000)
        worn = Change("item", "", ("Body Armour", ""))
        self.assertEqual(cost(worn, [], "gear", [unique("Kaom's Heart", "Plate")]), 90)
        self.assertIsNone(cost(worn, [], "gear", [unique("Prism", "Diamond")]))   # its version sets the price
        self.assertIsNone(cost(worn, [], "gear", [rare("armour.chest", [], [])]))

    def test_only_a_few_prices_are_asked_for_with_a_sensible_limit(self):
        plan = choose(self.f, [offer("support", self.support, 40)], [100])[0]
        ask = to_check(self.f, [offer("rune", self.good, None), offer("same socket", self.other, None)], plan)
        self.assertEqual([p.title for p, _ in ask], ["rune"])
        self.assertLessEqual(len(ask), CHECKS)
        self.assertTrue(0 < ask[0][1] <= 100)
        gain = ask[0][0].score
        if gain < WHOLE / 2: self.assertLess(ask[0][1], 60)          # one small gain is not worth all that is left
        self.assertEqual(to_check(self.f, [offer("gem", self.support, None)], plan), [])  # already in the plan
        self.assertEqual(displaced(0.05, [(0.03, 10), (0.04, 25), (0.5, 90), (0.01, 0)]), 25)

    def test_steps_add_up_and_build_is_unchanged(self):
        before = self.f.pob.equip()[0]["FightDPS"]
        plan = choose(self.f, [offer("rune", self.good, 1), offer("support", self.support, 1)], [10])[0]
        self.assertEqual(plan.steps[0].after, plan.steps[1].before)
        self.assertEqual(plan.steps[-1].after, plan.after)
        self.assertAlmostEqual(self.f.pob.equip()[0]["FightDPS"], before, delta=1e-6 * before)


if __name__ == "__main__":
    unittest.main()
