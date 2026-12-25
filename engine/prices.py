"""Prices a player looked up on the trade site and typed in. Nothing is fetched here.

A price belongs to one search: its key comes from what the link searches for. After FRESH days it no longer counts,
because prices move, and the item is offered for checking again.
"""
import hashlib, json, os, re, time
from pathlib import Path

from . import trade_links

FRESH = 3          # days a price counts
FORGET = 60        # days until it is deleted
UNITS = {"div": "Divine Orb", "ex": "Exalted Orb"}
NONE = float("inf")  # the player found none for sale


def key(link):
    league, text = link.split("/")[-2], json.dumps(trade_links.decode(link), sort_keys=True)
    return hashlib.sha256(f"{league} {text}".encode()).hexdigest()[:16]


def title_key(title):
    """For what cannot be searched with a link."""
    return hashlib.sha256(f"title {title}".encode()).hexdigest()[:16]


def keys(proposal):
    """What has to be priced before the proposal's cost is known."""
    return [key(l) for l in proposal.links] or [title_key(proposal.title)]


class Seen:
    """{key: {name, amount, unit, at}}, amount None when there was none for sale. path None = not saved."""
    def __init__(self, path=None, now=time.time):
        self.path, self.now, self.all = path and Path(path), now, {}
        if self.path and self.path.is_file():
            try: self.all = {k: v for k, v in json.loads(self.path.read_text("utf-8")).items() if self.days(v) < FORGET}
            except (ValueError, KeyError, TypeError, AttributeError): pass

    def days(self, entry): return (self.now() - entry["at"]) / 86400

    def put(self, key, name, amount, unit="div"):
        if unit not in UNITS: raise ValueError("The price must be in div or ex.")
        if amount is not None and not 0 <= amount < 1e6: raise ValueError("The price must be a number.")
        self.all[key] = {"name": name, "amount": amount, "unit": unit, "at": self.now()}
        self._write()

    def forget(self, key):
        self.all.pop(key, None)
        self._write()

    def _write(self):
        if not self.path: return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(f".{os.getpid()}.tmp")
        temp.write_text(json.dumps(self.all, indent=1), "utf-8")
        temp.replace(self.path)

    def entry(self, key):
        """The entry with "old" added, or None."""
        e = self.all.get(key)
        return e and {**e, "old": self.days(e) >= FRESH}

    def price(self, key, market):
        """Exalted Orbs, NONE if there was none for sale, or None if unknown or too long ago."""
        e = self.entry(key)
        if not e or e["old"]: return None
        return NONE if e["amount"] is None else market.to_exalted(e["amount"], UNITS[e["unit"]])


CURRENCY = {"div": "Divine Orb", "divine": "Divine Orb", "divines": "Divine Orb", "ex": "Exalted Orb", "exalt": "Exalted Orb",
            "exalted": "Exalted Orb", "chaos": "Chaos Orb", "c": "Chaos Orb", "annul": "Orb of Annulment"}
AMOUNT = r"(\d[\d,]*(?:\.\d+)?|\.\d+)"
TYPED = re.compile(rf"\s*{AMOUNT}\s*([a-z]*)\s*", re.I)
NOTE = re.compile(rf"~\s*(?:b/o|price)\s+{AMOUNT}\s+([a-z-]+)", re.I)
ASKED = re.compile(rf"Asking Price:?\s*{AMOUNT}\s*[x\u00d7]?\s*((?:[A-Za-z']+ )*?(?:Orb of [A-Za-z]+|Orb|Mirror of Kalandra))", re.I)


def read(text, market):
    """What a player typed ("3.8 div") or pasted (a whole page of search results) -> (amount, unit, listings read).
    The cheapest listing counts; amount None = the page says there are none."""
    if m := TYPED.fullmatch(text):
        name = CURRENCY.get(m[2].lower() or "div")
        if not name: raise ValueError("Write the price like 3.8 div or 60 ex.")
        found = [(m[1], name)]
    else:
        found = ASKED.findall(text) or NOTE.findall(text)
        if not found:
            if re.search(r"Showing 0 results|No results found", text, re.I): return None, "div", 0
            raise ValueError("No prices found in that. Type one like 3.8 div, or copy the whole results page (Ctrl+A, Ctrl+C).")
    worth = [market.to_exalted(float(n.replace(",", "")), CURRENCY.get(c.lower(), c)) for n, c in found]
    worth = [w for w in worth if w is not None]
    rate = market.price("Divine Orb")
    if not worth: raise ValueError("Today's currency rates are not known, so that price cannot be converted.")
    ex = min(worth)
    return (round(ex / rate, 3), "div", len(found)) if rate and ex >= rate else (round(ex, 3), "ex", len(found))
