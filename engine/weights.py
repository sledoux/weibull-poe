"""How often each modifier appears: community estimates shown on PoE2DB (poe2db.tw/us/weightings), read page by page.

They were measured with recombinators by Krakenbul (Prohibited Library), not published by the game's makers. Where
PoE2DB has no estimate it shows 1; those count as unknown here and get the middle weight of the page. Pages are cached
on disk for a week; nothing from them is part of this repository.
"""
import html, json, os, re, time, urllib.request
from pathlib import Path

from .crafting import Mod

URL = "https://poe2db.tw/us/"
AGENT = "poe2-mod-reader/1.0"
FOLDER = Path(__file__).resolve().parent.parent / "cache"
DAYS = 7
PAGES = {"Body Armour": "Body_Armours", "Helmet": "Helmets", "Gloves": "Gloves", "Boots": "Boots", "Shield": "Shields", "Focus": "Foci",
         "Ring": "Rings", "Amulet": "Amulets", "Belt": "Belts", "Quiver": "Quivers", "Wand": "Wands", "Sceptre": "Sceptres",
         "Bow": "Bows", "Crossbow": "Crossbows", "Spear": "Spears", "Staff": "Staves", "Warstaff": "Quarterstaves",
         "One Hand Mace": "One_Hand_Maces", "Two Hand Mace": "Two_Hand_Maces", "Talisman": "Talismans"}
ATTRIBUTES = ("str", "dex", "int", "str_dex", "str_int", "dex_int", "str_dex_int")
SECTIONS = {"normal": "Item", "desecrated": "Desecrated"}


def fetch(page):
    request = urllib.request.Request(URL + page, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(request, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def key(lines):
    """A modifier's text in the same form for PoE2DB and Path of Building."""
    return " ".join(sorted(re.sub(r"[^a-z0-9.()+%-]+", " ", l.lower().replace("–", "-").replace("—", "-")).strip() for l in lines))


def read_page(text):
    """{(source, level, text): weight or None if PoE2DB does not know it}"""
    at = text.find("ModsView(")
    if at < 0: return {}
    data, out = json.JSONDecoder().raw_decode(text[at + len("ModsView("):])[0], {}
    for section, source in SECTIONS.items():
        for m in data.get(section) or []:
            lines = [html.unescape(re.sub(r"<[^>]+>", "", l)) for l in re.split(r"<br\s*/?>", m["str"])]
            weight = float(m["DropChance"])
            out[source, int(m["Level"]), key(lines)] = weight if weight > 1 else None
    return out


def patched(folder):
    """When the newest game patch was first noticed (engine/patch.py): anything downloaded before it is out of date."""
    try: return json.loads((Path(folder) / "patch.json").read_text("utf-8"))["since"]
    except (OSError, ValueError, KeyError): return 0


def page(name, folder=FOLDER, get=fetch):
    """read_page of a cached or freshly downloaded page; {} if there is none."""
    path = Path(folder) / f"weights-{name}.json"
    old = None
    if path.exists():
        try: old = json.loads(path.read_text("utf-8"))
        except ValueError: pass
    if not old or old["at"] < max(time.time() - DAYS * 86400, patched(folder)):
        try:
            rows = [[*k, w] for k, w in read_page(get(name)).items()]
            old = {"at": time.time(), "rows": rows}
            path.parent.mkdir(exist_ok=True)
            temp = path.with_suffix(f".{os.getpid()}.tmp")
            temp.write_text(json.dumps(old), "utf-8"); temp.replace(path)
        except (OSError, ValueError, KeyError): old = old or {"rows": []}
    return {(source, level, text): w for source, level, text, w in old["rows"]}


def names(info):
    """The page of a base, then pages of the same slot to borrow from."""
    if info["type"] == "Jewel": return [info["base"].replace(" ", "_")]
    first = PAGES.get(info["type"])
    if not first: return []
    mine = next((a for a in reversed(ATTRIBUTES) if f"{a}_armour" in info["tags"] or f"{a}_shield" in info["tags"]), None)
    if not mine: return [first]
    return [f"{first}_{mine}"] + [f"{first}_{a}" for a in reversed(ATTRIBUTES) if a != mine and "_" in a]


def weights(info, mods, folder=FOLDER, get=fetch):
    """({Mod: weight}, share of the ordinary modifiers whose weight is known). ({}, 0) if nothing is known."""
    found = {}
    for n, name in enumerate(names(info)):
        rows = page(name, folder, get)
        for m in mods:
            w = rows.get((m.source, m.level, key(m.lines)))
            if w and m not in found: found[m] = w
        ordinary = [m for m in mods if m.source == "Item"]
        if n == 0 and sum(m in found for m in ordinary) > len(ordinary) / 2: break
    if not found: return {}, 0.0
    middle = sorted(found.values())[len(found) // 2]
    return {m: found.get(m, middle) for m in mods}, sum(m in found for m in ordinary) / max(1, len(ordinary))


ALLOYS = ("Runic Alloy", "Adaptive Alloy", "Protective Alloy", "Expansive Alloy", "Swift Alloy", "Cyclonic Alloy", "Prismatic Alloy",
          "Mystic Alloy", "Sovereign Alloy", "Celestial Alloy", "Transcendent Alloy", "The Runebinder's Alloy", "The Runefather's Alloy")
CLASSES = {"Focus": "Foci", "Staff": "Staves", "Warstaff": "Quarterstaves"}


def read_alloy(text):
    """[[item class, side, level, lines]] from an alloy's page."""
    out = []
    for row in re.findall(r"<tr><td>(.*?)</td><td>(.*?)</td><td>(Prefix|Suffix)</td><td>(\d+)</td></tr>", text, re.S):
        plain = lambda t: html.unescape(re.sub(r"<[^>]+>", "", t)).replace("\u2014", "-").strip()
        out.append([plain(row[0]), row[2], int(row[3]), [plain(l) for l in re.split(r"<br\s*/?>", row[1])]])
    return out


def alloys(info, folder=FOLDER, get=fetch):
    """[(alloy, Mod)] that can go on this base, as PoE2DB lists them; Path of Building does not."""
    path = Path(folder) / "alloys.json"
    known = json.loads(path.read_text("utf-8")) if path.exists() else {}
    late = bool(known) and path.stat().st_mtime < patched(folder)
    if late or set(known) != set(ALLOYS):
        for name in ALLOYS:
            if name in known and not late: continue
            try: known[name] = read_alloy(get(name.replace(" ", "_").replace("'", "%27")))
            except OSError: continue
            time.sleep(0.5)
        path.parent.mkdir(exist_ok=True); path.write_text(json.dumps(known), "utf-8")
    if info["type"] == "Jewel": return []
    kind = CLASSES.get(info["type"], info["type"])
    names = {kind.lower(), kind.lower() + "s", PAGES.get(info["type"], kind).replace("_", " ").lower()}
    return [(name, Mod(f"{name}: {' / '.join(lines)}", side, f"{name} {side}", level, tuple(lines), source="Alloy"))
            for name, rows in known.items() for cls, side, level, lines in rows if cls.lower() in names]
