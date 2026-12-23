import pickle, sys, unittest
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.changes import Change
from engine.free_fixes import Finder, plain, summary, workers
from engine.optimizers import tree_jewels as tj

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()


def same(test, a, b):
    for x, y in zip(a[:2], b[:2]):
        for k, v in y.items():
            if isinstance(v, float): test.assertAlmostEqual(x[k], v, delta=1e-6 * max(1, abs(v)), msg=k)


class ChangeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.f = Finder(XML)
        cls.t = t = tj.Tree(cls.f)
        normal, sets = tj.State(t).used()
        t.points["cost_used"] = normal + max(sets)
        t.loss = {i: 0.0 for i in t.alloc if t.nodes[i]["takeable"]}
        t.breaks, t.doubt, t.touches = set(), {}, set()
        t.attribute = 1
        cls.jewels = tj.Jewels(t)
        cls.jewels.worth = {i: 1.0 for i in cls.jewels.affix}
        cls.raw = cls.jewels.rare("Emerald", ["JewelCompanionDamage", "JewelAttackSpeed"])[0]

    def check(self, state):
        """Trying and applying agree, and the build comes back unchanged."""
        c = pickle.loads(pickle.dumps(Change("tree", "", state.args())))
        tried, applied = self.f.try_change(c), self.f.together([c])
        self.assertIsNotNone(applied, c.args)
        same(self, tried, applied)
        same(self, self.f.pob.equip(), self.f.base)

    def test_respecs_of_every_point_kind(self):
        t = self.t
        for mode in (0, 1, 2):
            with self.subTest(mode=mode):
                value = {i: 1.0 for i, n in t.nodes.items() if n["takeable"] and i not in t.alloc and n["type"] in ("Normal", "Notable")}
                path = max(t.paths(tj.State(t), mode, value, 3))[1]
                states = list(t.pay(tj.State(t).but(add=[(n, mode) for n in path]), set(path), mode, t.loss))
                self.assertTrue(states)
                self.check(states[0])

    def test_path_to_a_new_socket(self):
        t = self.t
        value = {i: 0.0 for i, n in t.nodes.items() if n["takeable"] and i not in t.alloc}
        path = min((p for _, p in t.paths(tj.State(t), 0, value, 8) if t.nodes[p[-1]]["type"] == "Socket"), key=len)
        grown = tj.State(t).but(add=[(n, 0) for n in path], jewels=[(path[-1], self.raw)])
        self.check(next(t.pay(grown, set(path), 0, t.loss)))

    def test_attribute_nodes_can_change(self):
        s = tj.State(self.t)
        s.attrs[next(i for i, n in self.t.nodes.items() if n["alloc"] and n["attribute"] and n["chosen"] == 2)] = 3
        self.check(s)

    def test_illegal_trees_are_refused(self):
        t = self.t
        value = {i: 0.0 for i, n in t.nodes.items() if n["takeable"] and i not in t.alloc}
        path = max((p for _, p in t.paths(tj.State(t), 0, value, 4)), key=len)
        for name, s in {"too many points": tj.State(t).but(add=[(n, 0) for n in path]),
                        "not connected": tj.State(t).but(add=[(path[-1], 0)], remove=[next(i for i, d in t.dependents(t.alloc, set()).items() if len(d) == 1 and t.nodes[i]["takeable"])]),
                        }.items():
            with self.subTest(name):
                self.assertIsNone(self.f.together([Change("tree", "", s.args())]))
                same(self, self.f.pob.equip(), self.f.base)

    def test_rare_jewels_are_possible(self):
        affix = self.jewels.affix
        for base in ("Ruby", "Emerald", "Sapphire", "Time-Lost Ruby"):
            for size in (2, 3, 4):
                sets = self.jewels.combos(base, size, self.t.sockets[0])
                self.assertTrue(sets)
                for _, ids in sets:
                    self.assertEqual(len(ids), size)
                    self.assertLessEqual(max(Counter(affix[i]["type"] for i in ids).values()), 2)
                    self.assertEqual(len({affix[i]["group"] for i in ids}), size)
                    self.assertTrue(all(base in affix[i]["bases"] for i in ids))

    def test_unique_jewels(self):
        t, found = self.t, {u["name"]: u for u in plain(self.jewels.lua.uniques())}
        for name in ("Megalomaniac", "From Nothing", "Against the Darkness", "Heart of the Well", "Voices", "The Adorned"):
            self.assertIn(name, found)
        socket = t.sockets[0]
        # Megalomaniac's notable does the same as taking that notable.
        notable = next(i for i, n in t.nodes.items() if n["name"] == "Marked for Sickness")
        text = self.jewels.text(found["Megalomaniac"], ["Allocates Marked for Sickness"])
        by_jewel, by_point = tj.State(t).but(jewels=[(socket, text)]), tj.State(t).but(jewels=[(socket, "")], add=[(notable, 0)])
        (_, a), (_, b) = t.rate([by_jewel, by_point])
        self.assertAlmostEqual(a[0]["FightDPS"], b[0]["FightDPS"], delta=1)
        # Voices opens sockets, and the jewels in them count.
        voices = self.jewels.text(found["Voices"], [found["Voices"]["options"][0]["line"]])
        extra = [(s, self.raw) for s in plain(self.jewels.lua.sinister(2))]
        self.assertEqual(len(extra), 2)
        (alone, _), (filled, _) = t.rate([tj.State(t).but(jewels=[(socket, voices)]), tj.State(t).but(jewels=[(socket, voices)] + extra)])
        self.assertGreater(filled, alone)
        self.check(tj.State(t).but(jewels=[(socket, voices)] + extra))


class ProposeTest(unittest.TestCase):
    def test_proposals_hold_up(self):
        old, tj.ROUNDS, tj.CONTEXT = (tj.ROUNDS, tj.CONTEXT), 1, 40
        try:
            with workers(XML) as pool:
                f = Finder(XML, pool=pool)
                found = tj.propose(f, {})
        finally:
            tj.ROUNDS, tj.CONTEXT = old
        same(self, f.pob.equip(), Finder(XML).base)
        self.assertEqual(f.steps, [])
        self.assertTrue(any(not p.doubts for p in found))
        self.assertEqual([p.score for p in found], sorted((p.score for p in found), reverse=True))
        for p in found:
            with self.subTest(p.title):
                self.assertGreater(p.score, 0)
                self.assertTrue(p.how)
                after = summary(f.together(p.changes))
                for k in ("dps", "ehp", "weakest_hit"): self.assertAlmostEqual(after[k], p.after[k], delta=1e-4 * p.after[k])
                jewel = any(c.kind == "item" or c.args[2] for c in p.changes)
                self.assertEqual(p.cost.likely, None if jewel else 0.0)


if __name__ == "__main__":
    unittest.main()
