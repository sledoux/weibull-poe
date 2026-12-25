"""The page's server, with the made-up builds in tests/data only."""
import base64, json, sys, tempfile, threading, time, unittest, urllib.error, urllib.request, zlib
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import server as module
from engine.server import Server

xml = lambda name: (ROOT / "tests" / "data" / f"{name}.xml").read_bytes()
code = lambda name: base64.urlsafe_b64encode(zlib.compress(xml(name))).decode()


class Rates:
    price = staticmethod(lambda name: {"Divine Orb": 100.0, "Exalted Orb": 1.0}.get(name))
    to_exalted = staticmethod(lambda n, c="Divine Orb": None if Rates.price(c) is None else n * Rates.price(c))


class ServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.server = Server(cls.folder.name)
        cls.address = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.job.stop(); cls.server.shutdown(); cls.server.server_close(); cls.folder.cleanup()

    def ask(self, path, data=None, **headers):
        """(status, answer)"""
        base = {"Origin": self.address, "Content-Type": "application/json"} if data is not None else {}
        r = urllib.request.Request(self.address + path, None if data is None else json.dumps(data).encode(),
                                   {k: v for k, v in (base | headers).items() if v})
        try:
            with urllib.request.urlopen(r, timeout=30) as a: return a.status, a.read()
        except urllib.error.HTTPError as e:
            with e: return e.code, e.read()

    def call(self, path, data=None):
        status, body = self.ask(path, data)
        self.assertEqual(status, 200, body)
        return json.loads(body)

    def finish(self):
        end = time.time() + 240
        while (job := self.call("/api/job"))["state"] == "running" and time.time() < end: time.sleep(0.2)
        self.assertEqual(job["state"], "done", job)
        return job


class AccessTest(ServerCase):
    def test_other_websites_get_nothing(self):
        for path in ("/", "/api/state", "/api/job"):
            self.assertEqual(self.ask(path, Host="evil.example")[0], 403)
        data = {"text": code("bow"), "where": "top"}
        self.assertEqual(self.ask("/api/add", data, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.ask("/api/add", data, Origin=None)[0], 403)
        self.assertEqual(self.ask("/api/add", data, **{"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self.call("/api/state")["top"], [])

    def test_builds_are_added_once_and_only_others_can_be_removed(self):
        mine = self.call("/api/add", {"text": code("bow"), "where": "mine"})["ids"]
        self.assertEqual(self.call("/api/add", {"text": code("bow"), "where": "mine"})["ids"], mine)
        top = self.call("/api/add", {"text": code("dot") + "\n" + code("spark-mine"), "where": "top"})["ids"]
        state = self.call("/api/state")
        self.assertEqual([b["id"] for b in state["mine"]], mine)
        self.assertEqual({b["id"] for b in state["top"]}, set(top))
        outside = Path(self.folder.name).parent / "weibull-outside.xml"
        for bad in (mine[0], "../weibull-outside.xml", str(outside), "top/../" + mine[0], None, 3):
            self.assertEqual(self.ask("/api/remove", {"id": bad})[0], 400)
        for b in top: self.call("/api/remove", {"id": b})
        self.assertEqual(self.call("/api/state")["top"], [])
        self.assertEqual(self.server.library.read(mine[0]), xml("bow"))

    def test_mistakes_are_explained(self):
        for path, data in (("/api/add", {"text": "hello", "where": "mine"}), ("/api/add", {"text": code("bow"), "where": "../x"}),
                           ("/api/run", {"kind": "check", "build": "../../README.md"}), ("/api/run", {"kind": "rm"}),
                           ("/api/run", {"kind": "advise", "budget": "lots"}), ("/api/run", {"kind": "check", "death": "boredom"}),
                           ("/api/run", {"kind": "check", "damage": "Silly"})):
            status, body = self.ask(path, data)
            self.assertEqual(status, 400); self.assertTrue(json.loads(body)["error"])
        self.assertEqual(self.ask("/api/nothing", {})[0], 404)
        self.assertEqual(self.ask("/../README.md")[0], 404)

    def test_prices_are_remembered(self):
        with mock.patch.object(module, "market", return_value=Rates):
            say = lambda **d: self.call("/api/price", {"key": "0" * 16, "name": "Prism", **d})["seen"]
            self.assertEqual(say(text="136 div")["text"], "136 div")
            self.assertEqual(self.server.seen.price("0" * 16, Rates), 13600)
            self.assertEqual(say(none=True)["text"], "none for sale")
            self.assertIsNone(say(text=""))
            for bad in ({"key": "../x", "text": "1"}, {"key": "0" * 16, "text": "cheap"}):
                self.assertEqual(self.ask("/api/price", bad)[0], 400)

    def test_missing_path_of_building_is_reported(self):
        with mock.patch.object(module, "find_pob", side_effect=FileNotFoundError):
            self.assertEqual(self.call("/api/state")["pob"], {"ok": False})


class WorkbenchTest(ServerCase):
    """Test an item, look at modifiers, craft: the way the page asks for them."""
    def test_all(self):
        with mock.patch.dict("os.environ"):
            mine = self.call("/api/add", {"text": code("bow"), "where": "mine"})["ids"][0]
            def run(kind, **more):
                self.call("/api/run", {"kind": kind, "build": mine, "death": "one", "damage": "Physical", **more})
                return self.finish()["result"]
            card = run("check")
            self.assertIn("Boots", [p["slot"] for p in card["places"]])
            boots = "Item Class: Boots\nRarity: Rare\nX\nRawhide Boots\n--------\nItem Level: 82\n--------\n+150 to maximum Life\n~b/o 1 divine"
            t = run("test", text=boots)
            self.assertEqual(len(t["places"]), 1); self.assertGreater(t["places"][0]["after"]["ehp"], 0)
            m = run("modifiers", slot="Boots", base=None)
            self.assertIn("Movement Speed", m["modifiers"][0]["text"]); self.assertTrue(m["modifiers"][0]["useful"])
            life = next(x for x in m["modifiers"] if "to maximum Life" in x["text"] and len(x["tiers"]) > 3)
            self.assertTrue(life["useful"]); self.assertGreater(life["effect"]["ehp"], 0)
            c = run("craft", slot="Boots", base=m["base"], level=82, need=1, wants=[{"id": life["tiers"][2]["id"], "must": True}])
            for k in ("average", "steps", "materials", "item", "finished"): self.assertTrue(c[k], k)
            for bad in ({"wants": []}, {"slot": "../x", "wants": [{"id": "x"}]}, {"wants": ["x"]}, {"wants": [{"id": "x"}], "level": 1000}):
                self.assertEqual(self.ask("/api/run", {"kind": "craft", "build": mine, "slot": "Boots", "base": m["base"], **bad})[0], 400)
            self.assertEqual(self.ask("/api/run", {"kind": "test", "build": mine, "text": " "})[0], 400)


class RunTest(ServerCase):
    def test_check_compare_and_stop(self):
        mine = self.call("/api/add", {"text": code("spark-mine"), "where": "mine"})["ids"][0]
        self.call("/api/run", {"kind": "check", "build": mine})
        self.assertEqual(self.ask("/api/run", {"kind": "check", "build": mine})[0], 400)  # one at a time
        card = self.finish()["result"]
        self.assertGreater(card["dps"], 0); self.assertIn("Spark", card["label"])

        self.assertEqual(self.ask("/api/run", {"kind": "compare", "build": mine})[0], 400)  # nobody to compare with
        self.call("/api/add", {"text": code("spark-offence") + " " + code("spark-defence"), "where": "top"})
        self.call("/api/run", {"kind": "compare", "build": mine, "opener": False})
        c = self.finish()["result"]
        self.assertAlmostEqual(c["mine"]["dps"], card["dps"], delta=1e-6 * card["dps"])
        self.assertEqual(len(c["others"]), 2); self.assertTrue(c["ready"]); self.assertTrue(c["advice"])

        self.call("/api/run", {"kind": "compare", "build": mine})
        process = self.server.job.process
        self.call("/api/stop", {})
        process.join(20)
        self.assertFalse(process.is_alive())
        self.assertEqual(self.call("/api/job")["state"], "idle")
        self.call("/api/run", {"kind": "check", "build": mine}); self.finish()


if __name__ == "__main__":
    unittest.main()
