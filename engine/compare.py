"""Puts a build next to others (top players', a guide's) and tries what they do differently on it.

Builds come in as Path of Building codes the player copied, e.g. with the copy button on a poe.ninja character page.
Nothing is downloaded: poe.ninja closes its builds data to other programs (poe.ninja/docs/api).

Every build is measured the same way against the enemy set in the player's own build. Then each piece of gear, passive
and support the others use and the player does not is tried on the player's build and recalculated by Path of Building.
"""
import base64, re, zlib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from math import exp, log
from pathlib import Path
from statistics import median

from .changes import Change
from .free_fixes import MAX_POINTS, MIN_SCORE, PARRY_EVERY, WORKERS, Finder, plain, problems, score, summary, workers
from .pob import Pob
from .prices import NONE, Seen, key
from .pricing import listed
from .trade_links import Exact, decode as decode_link

CODE = re.compile(r"e[AFJN][A-Za-z0-9_+/-]{500,}={0,2}")  # zlib, at any compression level
BIG = 50_000_000     # no real build is larger once unpacked
PRICEY = 0.9         # an idea that leaves less than this of anything measured is a trade-off, not a plain gain
FAR = 1.25           # offence and defence this far apart, compared with the others, is worth pointing out
ENOUGH = 0.5         # share of the other builds that makes something common
SHOWN = ["Life", "EnergyShield", "Armour", "Evasion", "EffectiveBlockChance", "FireResist", "ColdResist", "LightningResist",
         "ChaosResist", "EffectiveMovementSpeedMod", "SpiritUnreserved"]


def family(skill):
    """Skills that are played and scaled the same way: which beast a companion is does not make it another build."""
    return "Companion" if skill.startswith("Companion: ") else skill


def decode(text):
    """Every PoE2 build in a text: Path of Building codes, or a build file itself. Anything else is ignored."""
    if "<PathOfBuilding2" in text[:500]:
        return [text.encode()]
    out = []
    for code in CODE.findall(text):
        code = code.rstrip("=").replace("+", "-").replace("/", "_")
        try:
            unpack = zlib.decompressobj()
            xml = unpack.decompress(base64.urlsafe_b64decode(code + "=" * (-len(code) % 4)), BIG)
        except (ValueError, zlib.error):
            continue
        if unpack.eof and b"<PathOfBuilding2" in xml[:500] and xml not in out:
            out.append(xml)
    return out


def read(paths):
    """Builds in files and folders, without duplicates: [(name, xml)]."""
    out, seen = [], set()
    for path in map(Path, paths):
        for p in sorted(x for x in path.iterdir() if x.suffix in (".xml", ".txt")) if path.is_dir() else [path]:
            for xml in decode(p.read_bytes().decode("utf-8", "replace")):
                if xml not in seen:
                    seen.add(xml)
                    out.append((p.stem, xml))
    return out


@dataclass
class Build:
    name: str
    about: dict                 # engine/compare.lua, describe()
    stats: dict                 # free_fixes.summary
    more: dict                  # SHOWN
    switched: bool = False      # judged on another skill than the export's main one
    error: str = None

    @property
    def skill(self):
        return next((s["name"] for s in self.about["skills"] if s["main"]), "?")

    @property
    def label(self):
        return f"{self.about['ascendancy']} {self.skill}, level {self.about['level']}"

    @property
    def family(self):
        return family(self.skill)

    def jewels(self):
        return [j for j in self.about["jewels"] if j["name"]]

    def uniques(self):
        return {i["name"] for i in [*self.about["items"].values(), *self.jewels()] if i["rarity"] == "UNIQUE"}

    def notables(self):
        return {n["name"] for n in self.about["nodes"]}

    def supports(self, skill):
        return {g for s in self.about["skills"] if family(s["name"]) == family(skill) for g in s["supports"]}

    def gems(self):
        return {s["name"] for s in self.about["skills"]}


def helper(pob):
    if not hasattr(pob, "compare"):
        pob.compare = pob.lua.execute((Path(__file__).parent / "compare.lua").read_text("utf-8"))
    return pob.compare


class Loaded(Finder):
    """A Finder whose build faces a given enemy and is judged on the skill that does the damage."""
    def __init__(self, xml, goal, parry_every, enemy):
        self.pob, self.goal, self.pool, self.steps = Pob(), goal, None, []
        self.pob.load(xml)
        lua = helper(self.pob)
        lua.face(self.pob.table(enemy))
        self.switched = lua.pick_main()
        self.pob.api.start_fight(self.pob.table({"parryEvery": parry_every} if parry_every else {}))
        self.base = self.pob.equip()


def about(finder):
    d = plain(helper(finder.pob).describe())
    for k in ("nodes", "jewels", "skills", "ticked", "minions"): d[k] = d[k] or []
    d["items"] = d["items"] or {}
    for s in d["skills"]: s["supports"] = s["supports"] or []
    return d


def measure(name, xml, goal, parry_every, enemy):
    """One build in its own process; a build PoB cannot handle must not stop the rest."""
    try:
        f = Loaded(xml, goal, parry_every, enemy)
        return Build(name, about(f), summary(f.base), {k: f.base[0].get(k, 0) for k in SHOWN}, f.switched)
    except Exception as e:
        return Build(name, None, None, None, error=f"{type(e).__name__}: {str(e)[:200]}")


# -- trying their things on ----------------------------------------------------------------------

@dataclass
class Idea:
    change: Change
    kind: str                                    # item | passive | support
    users: list = field(default_factory=list)    # builds it comes from
    issues: list = field(default_factory=list)   # what has to be solved before it works
    price: float = None                          # Exalted Orbs
    link: str = None                             # trade search for it
    versions: bool = False                       # its lines set the price, so only a search for them tells
    score: float = 0.0
    after: dict = None


def items(mine, others):
    found = {}
    for b in others:
        for slot, item in b.about["items"].items():
            now = mine.about["items"].get(slot)
            unique = item["rarity"] == "UNIQUE"
            if unique and item["name"] in mine.uniques():
                continue
            for place in ("Ring 1", "Ring 2") if slot.startswith("Ring") else (slot,):
                key = (place, item["name"] if unique else item["raw"])
                if key not in found:
                    title = f"{place}: {item['name']}" + ("" if unique else f" (rare {item['base']})")
                    found[key] = Idea(Change("worn", title, (place, item["raw"]), item["lines"] or [],
                                             (now or {}).get("lines") or []), "item")
                found[key].users.append(b)
    return list(found.values())


def jewels(mine, others):
    """Their jewels in the player's own sockets. Those that work on passives around them are left out: they depend on the place."""
    found = {}
    for b in others:
        for j in b.jewels():
            if j["radius"] or j["rarity"] == "UNIQUE" and j["name"] in mine.uniques(): continue
            lines = j["lines"] or []
            for spot in mine.about["jewels"]:
                key = (spot["socket"], tuple(sorted(lines)))
                if key not in found:
                    title = f"Jewel in place of {spot['name']}: " if spot["name"] else "Jewel in your empty socket: "
                    found[key] = Idea(Change("worn", title + (j["name"] if j["rarity"] == "UNIQUE" else f"a rare {j['base']}"),
                                             (f"Jewel {spot['socket']}", j["raw"]), lines, spot.get("lines") or []), "item")
                found[key].users.append(b)
    return list(found.values())


def anoints(mine, others):
    """The passive their amulet is anointed with, on the player's own amulet."""
    own, found = mine.about["items"].get("Amulet"), {}
    old = own and re.search(r"Allocates ([^\n]+)", own["raw"])
    for b in others if old else []:
        new = re.search(r"Allocates ([^\n]+)", b.about["items"].get("Amulet", {}).get("raw", ""))
        if not new or new[1] == old[1] or new[1] in mine.notables(): continue
        if new[1] not in found:
            raw = own["raw"].replace(old[0], new[0], 1)
            found[new[1]] = Idea(Change("worn", f"Amulet: anoint {new[1]} instead of {old[1]}", ("Amulet", raw), [new[0]], [old[0]]), "item")
        found[new[1]].users.append(b)
    return list(found.values())


def supports(finder, mine, others):
    """Supports the others put in a skill that the player uses too, each in the best socket for it."""
    options = {s["group"]: {o["name"]: o["id"] for o in s["options"] or []} for s in plain(finder.pob.api.supports()) or []}
    users = {}
    for own in mine.about["skills"]:
        for b in others:
            for name in b.supports(own["name"]) - set(own["supports"]):
                if name in options.get(own["group"], {}):
                    users.setdefault((own["group"], options[own["group"]][name]), []).append(b)
    return [Idea(c, "support", users[c.args[0], c.args[2]]) for c in (finder.supports(set(users)) if users else [])]


def passives(finder, mine, others):
    """Notables and keystones the others took that are a few points away, paid for with the least useful points."""
    have, users = {n["id"] for n in mine.about["nodes"]}, {}
    for b in others:
        for n in b.about["nodes"]:
            if n["id"] not in have and not n["ascendancy"]: users.setdefault(n["id"], []).append(b)
    near = [(0, a) for a in plain(finder.pob.api.additions(MAX_POINTS)) or [] if a["id"] in users]
    return [Idea(c, "passive", users[c.args[3]]) for c in (finder.passives(near) if near else [])]


def target(idea):
    """What an idea is really about, so that only the best way of doing it is shown."""
    c = idea.change
    return ("passive", c.args[3]) if idea.kind == "passive" else (c.args[0], c.args[2]) if idea.kind == "support" else \
        c.title.split(": ", 1)[1]


def ideas(finder, mine, others, prices=None, seen=None):
    exact, seen = Exact(finder.pob, prices and prices.league or "Standard"), seen or Seen()
    every = items(mine, others) + jewels(mine, others) + anoints(mine, others) + supports(finder, mine, others) + passives(finder, mine, others)
    kept = []
    for idea, new in zip(every, finder.try_all([i.change for i in every])):
        if new is None: continue
        idea.score, idea.after = score(new, finder.base, finder.goal), summary(new)
        if idea.score < MIN_SCORE: continue
        idea.issues = problems(new, finder.base)
        if new[0].get("OffhandDropped"): idea.issues.append("your off-hand has to come off")
        for k, name in (("dps", "damage"), ("ehp", "effective HP"), ("weakest_hit", "weakest maximum hit")):
            left = idea.after[k] / max(mine.stats[k], 1e-9)
            if left < PRICEY: idea.issues.append(f"costs {100 * (1 - left):.0f}% of your {name}")
        if idea.kind == "item" and "UNIQUE" in idea.change.args[1][:20] and " anoint " not in idea.change.title:
            idea.link = exact.link(idea.change.args[1])
            idea.versions = decode_link(idea.link)["name"] in exact.versions
            if prices:
                own = seen.price(key(idea.link), prices)
                if own == NONE: continue
                idea.price = own if own is not None else listed(idea.link, prices, exact.versions)
        kept.append(idea)
    kept.sort(key=lambda i: (len(i.issues) + len(i.change.doubts) > 0, -i.score))
    best = {}
    for i in kept: best.setdefault(target(i), i)
    return sorted(best.values(), key=lambda i: -i.score)


# -- the comparison ------------------------------------------------------------------------------

def survival(stats):
    return exp((log(max(stats["ehp"], 1)) + log(max(stats["weakest_hit"], 1))) / 2)


def balance(mine, others):
    """(your damage, your survival) as a share of the others' middle value, and the goal that follows from it."""
    offence = mine.stats["dps"] / max(median(b.stats["dps"] for b in others), 1e-9)
    defence = survival(mine.stats) / median(survival(b.stats) for b in others)
    goal = "offense" if offence * FAR < defence else "defense" if defence * FAR < offence else "balanced"
    return offence, defence, goal


def common(mine, others, what):
    """[(name, how many of the others)] for things most of them have and the player does not."""
    count = Counter(x for b in others for x in what(b))
    return [(x, n) for x, n in count.most_common() if n >= max(1, ENOUGH * len(others)) and x not in what(mine)]


@dataclass
class Comparison:
    mine: Build
    others: list      # Builds that could be measured
    failed: list      # Builds PoB could not handle
    alike: list       # the others that share the player's main skill; what the balance is judged against
    offence: float    # None, like defence, when there are none: damage of different skills says nothing about balance
    defence: float
    goal: str         # what the balance suggests working on
    ideas: list


def prepare(xml):
    """(the player's build with the skill that does the damage as its main one, its enemy, whether that changed it)"""
    pob = Pob()
    pob.load(xml)
    lua = helper(pob)
    enemy, switched = plain(lua.enemy()) or {}, lua.pick_main()
    if switched:
        main = pob.lua.eval("build.mainSocketGroup")
        xml = re.sub(rb'mainSocketGroup="\d+"', b'mainSocketGroup="%d"' % main, xml, count=1)
    return xml, enemy, switched


def compare(xml, others, goal=None, parry_every=PARRY_EVERY, prices=None, tell=lambda text: None, seen=None):
    """others: [(name, xml)]. goal None = judge ideas by what the balance suggests. tell(text) reports progress."""
    tell(f"Measuring your build and {len(others)} other{'s' * (len(others) > 1)}")
    xml, enemy, switched = prepare(xml)
    with ProcessPoolExecutor(max(1, min(WORKERS, len(others) + 1))) as pool:
        jobs = [pool.submit(measure, n, x, "balanced", parry_every, enemy) for n, x in [("you", xml), *others]]
        mine, *measured = [j.result() for j in jobs]
    mine.switched = switched
    if mine.error: raise ValueError(f"your build could not be calculated: {mine.error}")
    failed = [b for b in measured if b.error]
    measured = [b for b in measured if not b.error]
    if not measured: raise ValueError("none of the other builds could be calculated: " + "; ".join(b.error for b in failed))
    alike = [b for b in measured if b.family == mine.family]
    offence, defence, suggested = balance(mine, alike) if alike else (None, None, "balanced")
    name, *killer = (goal or "").split("/")  # what kills the player still counts when the balance picks the goal
    goal = "/".join([name or suggested, *killer])
    tell("Trying their choices on your build")
    with workers(xml, goal, parry_every) as pool:
        finder = Finder(xml, goal, parry_every, pool)
        return Comparison(mine, measured, failed, alike, offence, defence, suggested, ideas(finder, mine, measured, prices, seen))
