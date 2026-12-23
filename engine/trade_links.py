"""Links to searches on the official Path of Exile 2 trade site, for the player to open. Nothing is requested here.

The site keeps the whole search in the address: .../trade2/search/poe2/<league>/<base64url(gzip(query JSON))>. That is
the form Path of Building 0.27 builds (TradeHelpers.B64GzipEncode); older links used ?q=<JSON>.
"""
import base64, gzip, json, re
from urllib.parse import quote

SITE = "https://www.pathofexile.com/trade2/search/poe2"
LEAGUE = "Standard"
STATUS = "securable"  # instant buyout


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
