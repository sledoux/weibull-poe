"""Links to searches on the official Path of Exile 2 trade site, for the player to open. Nothing is requested here.

The site keeps the whole search in the address: .../trade2/search/poe2/<league>/<base64url(gzip(query JSON))>. That is
the form Path of Building 0.27 builds (TradeHelpers.B64GzipEncode); older links used ?q=<JSON>.
"""
import base64, gzip, json, re
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote

SITE = "https://www.pathofexile.com/trade2/search/poe2"
LEAGUE = "Standard"
STATUS = "securable"  # instant buyout
ALLOCATES = "2954116742"  # "Allocates ...", followed by the passive's number
ROLL = 0.85           # a search also accepts rolls this much lower than the item it is for
NUMBER = re.compile(r"[+-]?\(?[+-]?\d[\d.]*(?:-\d[\d.]*\))?")
RENAMED = {"all Companion Skills": "all Tamed Companion Skills"}  # PoB 0.27 -> trade site
VALUED = {"Voices"}   # uniques whose numbers set the price, though PoB lists one version


def url(query, league=LEAGUE):
    packed = gzip.compress(json.dumps(query, separators=(",", ":")).encode(), mtime=0)
    return f"{SITE}/{quote(league or LEAGUE, safe='')}/{base64.urlsafe_b64encode(packed).decode().rstrip('=')}"


def decode(link):
    """The query inside a link."""
    data = link.rsplit("/", 1)[1]
    return json.loads(gzip.decompress(base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))))


def stat_filter(hash_, text):
    """Filter for a trade stat at the values in `text`, e.g. "+41% to Fire Resistance" -> at least 41."""
    if re.search(r"\b(reduced|less|fewer)\b", text):
        return None  # the site may store these as negative numbers
    numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]
    if re.search(r"\d[\d.]* to \d", text):
        numbers = [sum(numbers[:2]) / 2]  # "Adds 10 to 20" is searched by its average
    out = {"id": f"explicit.stat_{hash_}"}
    if numbers:
        out["value"] = {"min": int(numbers[0]) if numbers[0] == int(numbers[0]) else round(numbers[0], 2)}
    return out


def rare(category, must, wanted, league=LEAGUE, missing=1, base=None):
    """Rare items with every filter in `must` and all but `missing` of those in `wanted`."""
    stats = [{"type": "and", "filters": must}]
    if wanted:
        stats.append({"type": "count", "filters": wanted, "value": {"min": max(1, len(wanted) - missing)}})
    filters = {"rarity": {"option": "nonunique"}}
    if category:
        filters["category"] = {"option": category}
    query = {"status": {"option": STATUS}, "stats": stats, "filters": {"type_filters": {"filters": filters}}}
    if base:
        query["type"] = base
    return url(query, league)


def unique(name, base, league=LEAGUE):
    return url({"status": {"option": STATUS}, "name": name, "type": base, "stats": [{"type": "and", "filters": []}]}, league)


def pattern(line):
    """A modifier without its numbers, to match an item's line with the trade site's text."""
    for old, new in RENAMED.items(): line = line.replace(old, new)
    return " ".join(NUMBER.sub("#", line).replace("+#", "#").split()).lower()


class Exact:
    """Searches for one exact item: a unique in the version that matters, or a rare with the same modifiers."""
    def __init__(self, pob, league=LEAGUE):
        lua = pob.lua.execute((Path(__file__).parent / "trade.lua").read_text("utf-8"))
        self.read, self.league, self.ids = lua.read, league, defaultdict(list)
        for s in lua.stats().values(): self.ids[pattern(s["text"])].append(s["id"])
        self.versions = {name: {pattern(l) for l in lines.values()} for name, lines in lua.versions().items()}
        for name in VALUED: self.versions.setdefault(name, set())

    def filters(self, lines):
        """[(filters of which one must match, the lines they stand for)]"""
        out, i = [], 0
        while i < len(lines):
            for n in (2, 1):  # one modifier can be spread over two lines
                line = " ".join(lines[i:i + n])
                if ids := self.ids.get(pattern(line)):
                    out.append(([self.filter(id_, line) for id_ in ids], lines[i:i + n]))
                    break
            i += n
        return out

    @staticmethod
    def filter(id_, line):
        found = {"id": id_}
        numbers = [abs(float(n)) for n in re.findall(r"\d+(?:\.\d+)?", line)]
        # The site may store "less" as a negative number, and an id with "|" already names one choice.
        if len(numbers) == 1 and not re.search(r"\b(reduced|less|fewer)\b", line) and not line.startswith("-"):
            low = numbers[0] if numbers[0] < 10 else numbers[0] * ROLL
            found["value"] = {"min": int(low) if low >= 10 else round(low, 2)}
        return found

    def link(self, raw):
        item = self.read(raw)
        name, lines, passives = item["name"], list(item["lines"].values()), list(item["passives"].values())
        found = self.filters(lines)
        if item["unique"]:
            differ = self.versions.get(name)
            if differ is None: return unique(name, item["base"], self.league)
            if passives: found = []
            elif differ: found = [(f, l) for f, l in found if any(pattern(x) in differ for x in l) or pattern(" ".join(l)) in differ]
        stats = [{"type": "and", "filters": [f[0] for f, _ in found if len(f) == 1]}]
        stats[0]["filters"] += [{"id": f"enchant.stat_{ALLOCATES}|{n}"} for n in passives]
        stats += [{"type": "count", "filters": f, "value": {"min": 1}} for f, _ in found if len(f) > 1]
        query = {"status": {"option": STATUS}, "type": item["base"], "stats": stats}
        if item["unique"]: query["name"] = name
        else: query["filters"] = {"type_filters": {"filters": {"rarity": {"option": "nonunique"}}}}
        return url(query, self.league)


def label(link):
    """What a link searches for, in a few words."""
    q = decode(link)
    kind = q.get("filters", {}).get("type_filters", {}).get("filters", {}).get("category", {}).get("option", "")
    return q.get("name") or "a rare " + (q.get("type") or kind.split(".")[-1] or "item")
