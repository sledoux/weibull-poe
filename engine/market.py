"""League prices in Exalted Orbs, from poe.ninja's public economy endpoints (documented at poe.ninja/docs/api).

One request at a time, cached on disk and refreshed only when older than a few hours. Offline, the last cache is
used and basis() says how old it is. A price nobody lists is None, never a guess.
"""
import json, os, time, urllib.parse, urllib.request
from pathlib import Path

URL = "https://poe.ninja/poe2/api/economy/"
AGENT = "poe2-price-cache/1.0"
FOLDER = Path(__file__).resolve().parent.parent / "cache"
HOURS = 4          # refresh when older than this
PAUSE = 0.5        # seconds between requests
EXCHANGE = ["Currency", "Fragments", "Runes", "Essences", "Ritual", "Abyss", "Breach", "Delirium", "Expedition",
            "Verisium", "Forgemarks", "Idols", "SoulCores", "UncutGems", "LineageSupportGems"]  # Ritual = omens, Abyss = bones
UNIQUES = ["UniqueWeapons", "UniqueArmours", "UniqueAccessories", "UniqueJewels", "UniqueFlasks", "UniqueCharms"]
THIN = 1.0         # divines traded lately; below this one odd listing can set the price


def fetch(path, **query):
    url = URL + path + ("?" + urllib.parse.urlencode(query) if query else "")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=20) as r:
        return json.load(r)


def read_overview(data):
    """An API answer -> [{name, price in exalted, ...}]. Amounts come in core.primary, with rates per one of it."""
    core = data["core"]
    rate = 1.0 if core["primary"] == "exalted" else core["rates"]["exalted"]
    names = {i["id"]: i["name"] for i in data.get("items", [])}
    out = []
    for l in data["lines"]:
        name, value = l.get("name") or names.get(l["id"]), l.get("primaryValue")
        if name and value:
            row = {"name": name, "ex": value * rate}
            if "volumePrimaryValue" in l: row["volume"] = l["volumePrimaryValue"] or 0
            if "listingCount" in l: row |= {"base": l.get("baseType"), "corrupted": bool(l.get("corrupted")), "listings": l["listingCount"]}
            out.append(row)
    return out


class Market:
    def __init__(self, league=None, folder=FOLDER, hours=HOURS, offline=False, get=fetch):
        self.folder, self.get, self.error = Path(folder), get, None
        self.data = self._read(league)
        if not offline and (not self.data or self.data["tried"] < time.time() - hours * 3600):
            try:
                self._refresh(league)
            except (OSError, ValueError, KeyError, IndexError) as e:
                self.error = f"{type(e).__name__}: {e}"
        self.league = self.data["league"] if self.data else league
        self.prices, self.uniques = {}, {}
        for kind, part in (self.data["parts"] if self.data else {}).items():
            for row in part["rows"]:
                if kind in UNIQUES: self.uniques.setdefault(row["name"].lower(), []).append(row)
                else: self.prices.setdefault(row["name"].lower(), row)

    def _read(self, league):
        found = []
        for p in self.folder.glob("market-*.json"):
            try: found.append(json.loads(p.read_text("utf-8")))
            except ValueError: pass
        return max((d for d in found if league in (None, d["league"])), key=lambda d: d["tried"], default=None)

    def _refresh(self, league):
        # The first league listed is the current challenge league.
        league = league or self.get("leagues")[0]["id"]
        old = self._read(league)
        parts, failed = dict(old["parts"]) if old else {}, 0
        for kind in EXCHANGE + UNIQUES:
            path = "stash/current/item/overview" if kind in UNIQUES else "exchange/current/overview"
            try:
                parts[kind] = {"at": time.time(), "rows": read_overview(self.get(path, league=league, type=kind))}
            except (OSError, ValueError, KeyError) as e:  # keep the older prices of that kind
                self.error = f"{kind}: {type(e).__name__}: {e}"
                failed += 1
                if failed > 2: break
            if self.get is fetch: time.sleep(PAUSE)
        if not parts: raise OSError(self.error or "no prices")
        self.data = {"league": league, "tried": time.time(), "parts": parts}
        self.folder.mkdir(exist_ok=True)
        path = self.folder / ("market-" + "".join(c if c.isalnum() else "-" for c in league) + ".json")
        temp = path.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(self.data), "utf-8")
        temp.replace(path)

    def price(self, name):
        """Exalted Orbs for one of a stackable item, or None."""
        if name.lower() == "exalted orb": return 1.0
        row = self.prices.get(name.lower())
        return row["ex"] if row else None

    def thin(self, name):
        """True if so little of it trades that the price may be off."""
        row = self.prices.get(name.lower())
        return bool(row) and row.get("volume", 0) < THIN

    def unique_price(self, name, base=None, corrupted=False):
        """Cheapest listed version of a unique, or None. Its rolls are not considered."""
        rows = [r for r in self.uniques.get(name.lower(), []) if base in (None, r["base"]) and (corrupted or not r["corrupted"])]
        return min((r["ex"] for r in rows), default=None)

    def to_exalted(self, amount, currency="Divine Orb"):
        short = {"divine": "Divine Orb", "chaos": "Chaos Orb", "exalted": "Exalted Orb"}
        value = self.price(short.get(currency.lower(), currency))
        return None if value is None else amount * value

    @property
    def updated(self):
        """Time of the oldest prices in use."""
        return min((p["at"] for p in self.data["parts"].values()), default=None) if self.data else None

    def age(self):
        """Hours since the prices were fetched, or None without any."""
        return None if self.updated is None else (time.time() - self.updated) / 3600

    def basis(self):
        if self.updated is None: return "no prices available"
        stale = f", {self.age():.0f}h old (could not refresh)" if self.error or self.age() > 2 * HOURS else ""
        return f"poe.ninja, {self.league}, {time.strftime('%Y-%m-%d', time.localtime(self.updated))}{stale}"


_market = None


def market():
    """The shared Market for the current league, loaded on first use."""
    global _market
    _market = _market or Market()
    return _market


def price(name): return market().price(name)
def unique_price(name, base=None): return market().unique_price(name, base)
def to_exalted(amount, currency="Divine Orb"): return market().to_exalted(amount, currency)
def age(): return market().age()
