import re, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tests"))
from engine.changes import Change
from engine.craft_data import Reader
from engine.free_fixes import Finder, workers
from engine.market import Market
from engine.optimizers import crafting
from test_market import recorded

XML = (ROOT / "builds" / "SaneSpirit.xml").read_bytes()


def poorer(f):
    """Give the build a rare with an open place, one without a socket, and a jewel worth replacing."""
    r, api = Reader(f), f.pob.api
    slots = {str(n): r.read(str(n), f.pob.item(n)) for n in list(f.pob.lua.eval("build.itemsTab.slots").keys())
             if f.pob.item(n) and not str(n).startswith(("Flask", "Charm"))}
    rares = [w for _, w in sorted(slots.items()) if w and w.item.rarity == "RARE" and not w.item.corrupted]
    opened = next(w for w in rares if w.info["armour"] and len(w.item.affixes) == 6 and not w.item.has("fractured"))
    drop = next(a for a in opened.item.affixes if "resistance" not in a.mod.tags)
    jewel = next(w for w in rares if w.item.jewel)
    bare = next(w for w in rares if w.info["sockets"] and w is not opened)
    text = "\n".join(l for l in bare.text(bare.item.affixes).split("\n") if not l.startswith(("Sockets:", "Rune:")) and "{rune}" not in l)
    lost = sum("{rune}" in l for l in bare.head)
    text = re.sub(r"Implicits: (\d+)", lambda m: f"Implicits: {int(m[1]) - lost}", text)
    steps = [Change("item", "", (opened.slot, opened.text([a for a in opened.item.affixes if a is not drop]))),
             Change("item", "", (bare.slot, text)),
             Change("item", "", (jewel.slot, "Rarity: RARE\nPlain Thing\nSapphire\nItem Level: 80\nImplicits: 0\n{suffix}+(5-7)% to Cold Resistance"))]
    for s in steps: f.apply_change(s)
    f.base = f.pob.equip()
    return opened.slot, bare.slot, jewel.slot


class CraftingOptimizerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(); cls.addClassCleanup(temp.cleanup)
        cls.market = Market(folder=temp.name, get=recorded)
        with workers(XML) as pool:
            cls.f = f = Finder(XML, pool=pool)
            cls.opened, cls.bare, cls.jewel = poorer(f)
            cls.before, cls.steps = f.pob.equip(), list(f.steps)
            cls.found = crafting.propose(f, {"market": cls.market})
            f.pool = None

    def test_build_is_left_alone(self):
        after = self.f.pob.equip()
        self.assertEqual(self.f.steps, self.steps)
        for x, y in zip(after[:2], self.before[:2]):
            for k, v in y.items():
                if isinstance(v, float): self.assertAlmostEqual(x[k], v, delta=1e-6 * max(1, abs(v)), msg=k)

    def test_taking_items_apart_changes_nothing(self):
        f = Finder(XML)
        r, read = Reader(f), 0
        for name in list(f.pob.lua.eval("build.itemsTab.slots").keys()):
            raw = f.pob.item(name)
            w = r.read(str(name), raw) if raw and not str(name).startswith(("Flask", "Charm")) else None
            if not w: continue
            read += 1
            got = f.pob.equip({name: w.text(w.item.affixes)})
            for k, v in f.base[0].items():
                if isinstance(v, float): self.assertAlmostEqual(got[0][k], v, delta=1e-6 * max(1, abs(v)), msg=f"{name} {k}")
        self.assertGreater(read, 5)

    def test_new_items_read_back_as_made(self):
        r, again = Reader(self.f), self.f.pob.lua.eval('function(raw) return new("Item"):Item(raw):BuildRaw() end')
        for p in self.found:
            slot, text = p.changes[0].args
            made, back = r.read(slot, text), r.read(slot, again(text))
            with self.subTest(p.title):
                self.assertEqual(sorted(a.mod.id for a in made.item.affixes), sorted(a.mod.id for a in back.item.affixes))
                self.assertLessEqual(max(map(made.item.count, ("Prefix", "Suffix")), default=0), 2 if made.item.jewel else 3)

    def titled(self, slot, text):
        return [p for p in self.found if p.title.startswith(slot + ":") and text in p.title]

    def test_finds_each_kind(self):
        exalts = self.titled(self.opened, "Exalted Orb")
        self.assertTrue(exalts)
        self.assertFalse(any(p.doubts for p in exalts))  # adding to an open place risks nothing
        self.assertTrue(self.titled(self.bare, "add a socket"))
        self.assertTrue(self.titled(self.jewel, "from a plain base"))
        self.assertTrue([p for p in self.found if "missing one" in p.title])

    def test_proposals_are_honest(self):
        for p in self.found:
            with self.subTest(p.title):
                self.assertGreater(p.score, 0)
                self.assertTrue(0 < p.chance <= 1)
                self.assertTrue(any("fail" in h for h in p.how))
                if p.cost.likely is not None:
                    self.assertLessEqual(p.cost.low, p.cost.likely); self.assertLessEqual(p.cost.likely, p.cost.high)
                    self.assertIn("poe.ninja", p.cost.basis); self.assertRegex(p.cost.basis, r"\d{4}-\d\d-\d\d")
                if "missing one" in p.title:
                    self.assertIsNone(p.cost.likely); self.assertTrue(p.links)
                if any(x in p.title for x in ("reforge", "bloodmark", "replace", " over ")): self.assertTrue(p.doubts)

    def test_no_prices_means_unknown_cost(self):
        with tempfile.TemporaryDirectory() as empty:
            c = crafting.Crafter(self.f, {"market": Market(folder=empty, offline=True)})
        self.assertIsNone(c.cost(["Exalted Orb", "Chaos Orb"]).likely)


if __name__ == "__main__":
    unittest.main()
