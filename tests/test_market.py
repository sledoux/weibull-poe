import json, sys, tempfile, time, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.market import Market

SAMPLE = json.loads((ROOT / "tests" / "data" / "market.json").read_text("utf-8"))  # recorded 2026-12-23, shortened


def recorded(path, league=None, type=None):
    if path == "leagues": return SAMPLE["leagues"]
    return SAMPLE.get(type, {"core": {"primary": "divine", "rates": {"exalted": 1}}, "lines": []})


def no_network(*_, **__):
    raise OSError("offline")


class MarketTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.live = Market(folder=self.temp.name, get=recorded)

    def test_prices_are_in_exalted(self):
        m = self.live
        self.assertEqual(m.league, "Conquerors of Wraeclast")
        self.assertEqual(m.price("Exalted Orb"), 1)
        self.assertAlmostEqual(m.price("Divine Orb"), 319.1)
        self.assertAlmostEqual(m.price("chaos orb"), 12.12, 2)
        self.assertAlmostEqual(m.to_exalted(2, "divine"), 638.2)
        self.assertAlmostEqual(m.to_exalted(10, "chaos"), 121.2, 1)

    def test_unknown_is_none(self):
        self.assertIsNone(self.live.price("Orb of Wishful Thinking"))
        self.assertIsNone(self.live.unique_price("Nobody's Hat"))
        self.assertIsNone(self.live.to_exalted(1, "Orb of Wishful Thinking"))

    def test_uniques(self):
        self.assertIsNone(self.live.unique_price("Voices"))  # only corrupted ones listed
        self.assertGreater(self.live.unique_price("Voices", corrupted=True), 100000)
        every = [self.live.unique_price("Grand Spectrum", b) for b in ("Ruby", "Emerald", "Sapphire")]
        self.assertEqual(self.live.unique_price("Grand Spectrum"), min(x for x in every if x))

    def test_cache_is_used_until_it_is_old(self):
        calls = []
        def count(*a, **k): calls.append(a); return recorded(*a, **k)
        Market(folder=self.temp.name, get=count)
        self.assertEqual(calls, [])
        Market(folder=self.temp.name, get=count, hours=0)
        self.assertTrue(calls)

    def test_offline_uses_the_last_prices_and_says_so(self):
        path = next(Path(self.temp.name).glob("market-*.json"))
        data = json.loads(path.read_text("utf-8"))
        data["tried"] -= 30 * 3600
        for part in data["parts"].values(): part["at"] -= 30 * 3600
        path.write_text(json.dumps(data), "utf-8")
        m = Market(folder=self.temp.name, get=no_network)
        self.assertAlmostEqual(m.price("Divine Orb"), 319.1)
        self.assertAlmostEqual(m.age(), 30, 1)
        self.assertIn("30h old", m.basis())

    def test_nothing_at_all(self):
        with tempfile.TemporaryDirectory() as empty:
            m = Market(folder=empty, get=no_network)
        self.assertIsNone(m.price("Divine Orb"))
        self.assertIsNone(m.age())
        self.assertEqual(m.basis(), "no prices available")


if __name__ == "__main__":
    unittest.main()
