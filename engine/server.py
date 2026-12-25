"""The page: a small web server for this computer only, in front of the same engine as the scripts.

It listens on 127.0.0.1 and answers only its own page: other websites open in the browser can reach a local server too,
so every request must name this address, and requests that change anything must come from the page itself.

One calculation runs at a time, in its own process: PoB changes the working folder and keeps a lot of memory, and a
crash in it must not take the page down.
"""
import hashlib, json, multiprocessing, os, re, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import report
from .compare import decode, measure, prepare, compare
from .advisor import advise
from .free_fixes import GOALS, PARRY_EVERY
from .library import Library
from .market import market
from .pob import find_pob
from .prices import Seen, read as read_price

TESTED = "0.27.0"        # the Path of Building version the numbers were checked with
LARGEST = 8_000_000      # bytes in one request: dozens of codes
KEEP = 4 * 3600          # seconds the ideas for a build are reused when only prices or the budget change
PAGE = Path(__file__).parent / "page.html"


def pob_state():
    try: folder = find_pob()
    except FileNotFoundError: return {"ok": False}
    for f in (folder / "manifest.xml", folder.parent / "manifest.xml"):
        if f.is_file() and (m := re.search(r'<Version[^>]*number="([^"]+)"', f.read_text("utf-8", "replace"))):
            return {"ok": True, "version": m[1], "tested": TESTED}
    return {"ok": True, "version": None, "tested": TESTED}


# -- calculations, each in its own process -------------------------------------------------------

def card(xml, parry_every, tell):
    """(the build with the skill that does the damage as its main one, its numbers for the page)"""
    tell("Path of Building is calculating your build")
    ready, enemy, switched = prepare(xml)
    b = measure("you", ready, "balanced", parry_every, enemy)
    if b.error: raise ValueError(f"Path of Building could not calculate this build: {b.error}")
    b.switched = switched
    return ready, report.build(b)


def calculate(kind, xml, others, goal, parry_every, budget, seen, found, tell, keep):
    """keep(x) hands back what the next calculation can reuse as `found`."""
    if kind == "check":
        return card(xml, parry_every, tell)[1]
    tell("Looking up today's prices")
    prices = market()
    rate = prices.price("Divine Orb")
    if kind == "compare":
        return report.comparison(compare(xml, others, goal, parry_every, prices, tell, seen), rate, goal, seen=seen)
    if not rate: raise ValueError("No prices could be loaded from poe.ninja. Check your internet connection and try again.")
    ready, mine, ideas = found or (*card(xml, parry_every, tell), None)
    a = advise(ready, [budget * rate], goal or "balanced", {"market": prices}, parry_every, tell=tell, seen=seen, found=ideas)
    if not found: keep((ready, mine, a.found))
    return report.advice(a, rate, seen) | {"mine": mine}


def _child(pipe, args):
    try: pipe.send(("done", calculate(*args, lambda text: pipe.send(("progress", text)), lambda x: pipe.send(("keep", x)))))
    except Exception as e: pipe.send(("error", str(e) or type(e).__name__))


class Job:
    """What runs now, or ran last."""
    def __init__(self):
        self.lock, self.process, self.number = threading.Lock(), None, 0
        self.state = {"state": "idle"}
        self.kept = None  # (what for, when, the ideas found)

    def reuse(self, what):
        """The ideas of an earlier calculation for exactly this, if recent."""
        return self.kept[2] if self.kept and self.kept[0] == what and time.time() - self.kept[1] < KEEP else None

    def start(self, kind, build, args, what=None):
        with self.lock:
            if self.state["state"] == "running": return False
            here, there = multiprocessing.Pipe(duplex=False)
            self.process = multiprocessing.Process(target=_child, args=(there, (kind, *args)))
            self.process.start()
            there.close()
            self.number += 1
            self.state = {"state": "running", "id": self.number, "kind": kind, "build": build, "progress": "Starting",
                          "started": time.time()}
        threading.Thread(target=self._follow, args=(here, self.process, self.state, what), daemon=True).start()
        return True

    def _follow(self, pipe, process, state, what_for):
        end = {"state": "error", "error": "The calculation stopped unexpectedly. Try again; if it keeps happening, restart Weibull."}
        try:
            while True:
                what, value = pipe.recv()
                if what == "progress": state["progress"] = value
                elif what == "keep": self.kept = what_for, time.time(), value
                else:
                    end = {"state": "done", "result": value} if what == "done" else {"state": "error", "error": value}
                    break
        except (EOFError, OSError):
            pass
        process.join()
        with self.lock:
            if self.state is state and state["state"] == "running":
                self.state = {k: state[k] for k in ("id", "kind", "build", "started")} | end | {"seconds": time.time() - state["started"]}

    def stop(self):
        with self.lock:
            if self.state["state"] != "running": return
            self.state = {"state": "idle"}
            kill(self.process)

    def show(self):
        s = dict(self.state)
        if s["state"] == "running": s["seconds"] = time.time() - s["started"]
        return s


def kill(process):
    """Ends a calculation together with its own helper processes."""
    if not process.is_alive(): return
    if os.name == "nt": subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else: process.terminate()


# -- the server ----------------------------------------------------------------------------------

class BadRequest(Exception): pass


def choice(value, allowed, name):
    if value not in allowed: raise BadRequest(f"unknown {name}")
    return value


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args): pass

    def reply(self, data, status=200, kind="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        for k, v in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                                 "connect-src 'self'; img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self, changes):
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if self.headers.get("Host") not in hosts: return False
        return not changes or (self.headers.get("Origin") in {f"http://{h}" for h in hosts}
                               and self.headers.get("Content-Type", "").split(";")[0] == "application/json")

    def do_GET(self):
        if not self.allowed(False): return self.reply({"error": "not allowed"}, 403)
        if self.path == "/": return self.reply(PAGE.read_bytes(), kind="text/html")
        if self.path == "/api/state":
            return self.reply({"pob": pob_state(), "mine": self.server.library.mine(), "top": self.server.library.top(),
                               "job": self.server.job.show()})
        if self.path == "/api/job": return self.reply(self.server.job.show())
        self.reply({"error": "not found"}, 404)

    def do_POST(self):
        if not self.allowed(True):
            self.close_connection = True
            return self.reply({"error": "not allowed"}, 403)
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 <= size <= LARGEST:
                self.close_connection = True
                return self.reply({"error": "That is too much text at once."}, 413)
            data = json.loads(self.rfile.read(size))
            action = {"/api/add": self.add, "/api/remove": self.remove, "/api/run": self.run, "/api/price": self.price, "/api/stop": self.stop}.get(self.path)
            if not action or not isinstance(data, dict): return self.reply({"error": "not found"}, 404)
            self.reply(action(data))
        except (BadRequest, ValueError, TypeError) as e:
            self.reply({"error": str(e)}, 400)

    def add(self, data):
        where = choice(data.get("where"), ("mine", "top"), "list")
        found = decode(str(data.get("text", "")))
        if not found:
            raise BadRequest("That is not a Path of Exile 2 build code. It should be one very long line of letters and numbers.")
        if where == "mine": found = found[:1]
        return {"ids": [self.server.library.add(xml, where) for xml in found]}

    def remove(self, data):
        if not self.server.library.remove(data.get("id")): raise BadRequest("no such build")
        return {}

    def price(self, data):
        """Remembers what the player typed or pasted as the price of one search. No text: forgets it again."""
        key, text = data.get("key"), str(data.get("text") or "")
        if not re.fullmatch(r"[0-9a-f]{16}", str(key)): raise BadRequest("unknown item")
        if data.get("none"): amount, unit, count = None, "div", 0
        elif not text.strip():
            self.server.seen.forget(key)
            return {"seen": None}
        else: amount, unit, count = read_price(text, market())
        self.server.seen.put(key, str(data.get("name", ""))[:200], amount, unit)
        return {"seen": report.lookup(key, "", None, self.server.seen)["seen"], "count": count}

    def stop(self, data):
        self.server.job.stop()
        return {}

    def run(self, data):
        kind, library = choice(data.get("kind"), ("check", "compare", "advise"), "calculation"), self.server.library
        goal = choice(data.get("goal"), (None, *GOALS), "goal")
        budget = float(data.get("budget") or 0)
        if not 0 <= budget <= 1e6: raise BadRequest("The budget must be a number of Divine Orbs.")
        xml = library.read(data.get("build"))
        if xml is None: raise BadRequest("Pick your build first.")
        others = []
        if kind == "compare":
            others = [(b["id"], x) for b in library.top() if (x := library.read(b["id"])) and x != xml]
            if not others: raise BadRequest("Add at least one other build to compare with.")
        parry_every, job = None if data.get("opener") else PARRY_EVERY, self.server.job
        what = hashlib.sha256(xml).hexdigest(), goal, parry_every
        args = (xml, others, goal, parry_every, budget, Seen(self.server.seen.path), job.reuse(what) if kind == "advise" else None)
        if not job.start(kind, data["build"], args, what): raise BadRequest("Something is still being calculated.")
        return {}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows it would let a second copy share the port

    def __init__(self, folder, port=0):
        self.library, self.job, self.seen = Library(folder), Job(), Seen(Path(folder) / "prices.json")
        super().__init__(("127.0.0.1", port), Handler)
