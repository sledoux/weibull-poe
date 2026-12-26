"""The workbench of the page: try one item on the build, see which modifiers it wants, and plan crafting them.

Numbers always come from whole items recalculated by PoB. Odds and costs come from craft_plan.py.
"""
import re
from pathlib import Path

from .craft_data import Affix, Reader, show
from .craft_plan import craft, link, with_alloys
from .free_fixes import Finder, breaks_build, plain, problems, score, summary
from .planner import Want
from .trade_links import NUMBER

LEVEL = 82             # item level where every modifier can appear
CHEAP = 1.0            # runes up to this many Divine Orbs are assumed when an item is tried on
MOST = 6               # modifiers in one craft; more would take far too long
SHORTLIST = 20         # runes worth trying again in the next socket, after all were tried in the first
LONGEST = 5000         # characters in one item
OFFHAND = "Weapon 2"
GEAR = ["Weapon 1", OFFHAND, "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Belt"]


def order(name):
    """Slots the way a character sheet lists them."""
    return GEAR.index(name) if name in GEAR else len(GEAR)


def places(about):
    """[{slot, name of what is in it, base}] from compare.about(): gear, then jewel sockets."""
    out = [{"slot": s, "name": i["name"] if i else "empty", "base": i and i["base"]} for s in GEAR for i in [about["items"].get(s)]]
    out += [{"slot": f"Jewel {j['socket']}", "name": j["name"] or "empty", "base": j.get("base")} for j in about["jewels"]]
    return sorted(out, key=lambda p: (order(p["slot"]), p["slot"]))


class Bench:
    def __init__(self, xml, goal, parry_every):
        self.f = Finder(xml, goal, parry_every)
        self.gear = self.f.pob.lua.execute((Path(__file__).parent / "gear.lua").read_text("utf-8"))

    def slots(self):
        """Every place for an item: worn ones, empty ones, allocated jewel sockets."""
        taken = self.f.pob.lua.eval("build.spec.allocNodes")
        return sorted((s for s, v in ((str(k), v) for k, v in self.f.pob.lua.eval("build.itemsTab.slots").items())
                       if s in GEAR or v.nodeId and taken[v.nodeId]), key=lambda s: (order(s), s))

    def named(self, slot):
        worn = plain(self.gear.worn(slot))
        return f"{slot} ({worn['name'] if worn else 'empty'})"

    # -- one item --------------------------------------------------------------------------------

    def fitted(self, slot, raw, prices=None):
        """(stats, changes) with the item worn as it would be used, with the best cheap runes. PoB itself counts 20% quality. Corrupted items stay as they are."""
        f, saved, base, n = self.f, self.f.pob.api.save(), self.f.base, len(self.f.steps)
        raw, added = self.gear.socketed(raw)
        limit = CHEAP * ((prices and prices.price("Divine Orb")) or 0)
        try:
            f.pob.api.apply_item(slot, raw)
            f.base, done = f.pob.equip(), [f"add {added} socket{'s' * (added > 1)} with an Artificer's Orb{' each' * (added > 1)}"] * bool(added)
            good = None
            for _ in range(4):  # sockets
                ideas = [c for c in f.items() if c.kind == "rune" and c.args[0] == slot and prices and (prices.price(c.args[2]) or 1e9) <= limit
                         and (good is None or c.args[2] in good)]
                rated = f.rate(ideas)
                if not rated: break
                best = rated[0]
                good = good or set(list(dict.fromkeys(c.args[2] for c in rated))[:SHORTLIST])
                f.apply_change(best)
                f.base = f.pob.equip()
                done.append(best.title.split(": ", 1)[1])
            return f.base, done
        finally:
            f.pob.api.restore(saved)
            f.base = base
            del f.steps[n:]

    def tried(self, slot, raw, prices=None):
        """What wearing the item does: as it is, and made ready."""
        as_is = self.f.try_all([self.worn(slot, raw)])[0]
        if as_is is None or slot == OFFHAND and as_is[0].get("OffhandDropped"): return None
        ready, done = self.fitted(slot, raw, prices)
        same = not done or score(ready, self.f.base, self.f.goal) <= score(as_is, self.f.base, self.f.goal)
        best = as_is if same else ready
        return {"slot": self.named(slot), "score": score(best, self.f.base, self.f.goal), "before": summary(self.f.base), "after": summary(best),
                "as_is": None if same else summary(as_is), "steps": [] if same else done,
                "problems": problems(best, self.f.base) + (["your off-hand has to come off"] if as_is[0].get("OffhandDropped") else [])}

    @staticmethod
    def worn(slot, raw):
        from .changes import Change
        return Change("worn", "", (slot, raw))

    def test(self, text, prices=None):
        """An item copied from the game or the trade site, in every place it fits. Best first."""
        raw = tidy(text)
        try: fits = [s for s in self.slots() if self.gear.fits(raw, s)]
        except Exception: fits = []
        if not fits: raise ValueError("Path of Building cannot read this as an item your character could wear. Copy the whole item: hover it in the game and press Ctrl+C.")
        out = [t for s in fits if (t := self.tried(s, raw, prices))]
        if not out: raise ValueError("Your character cannot wear this item.")
        return {"places": sorted(out, key=lambda t: -t["score"]), "unread": plain(self.gear.unread(raw)) or []}

    # -- crafting --------------------------------------------------------------------------------

    def base(self, slot, name, level=LEVEL):
        if slot not in self.slots(): raise ValueError("Pick one of your item slots.")
        raw = self.gear.blank(slot, name, level) if name else None
        w = Reader(self.f).read(slot, raw) if raw and self.gear.fits(raw, slot) else None
        if not w: raise ValueError(f"{name or 'Nothing'} does not fit there. Pick a base from the list.")
        return with_alloys(w)

    def families(self, w):
        """{id: tiers, best first} of the modifiers that can be planned. Different modifiers can share a group, such as every type of resistance."""
        char, out = self.gear.level(), {}
        for m in w.mods["Item"] + w.mods["Desecrated"] + [m for _, m in w.emotions if m.source == "Alloy"]:
            if m.level <= w.item.level and m.level * 0.8 <= char and m.lines: out.setdefault((m.side, m.group, tuple(map(bare, m.lines))), []).append(m)
        tiers = [sorted(ms, key=lambda m: (-m.level, m.id)) for ms in out.values()]
        return {ms[0].id: ms for ms in tiers}

    def staying(self, names):
        """Off-hand bases that do not come off again: a bow keeps quivers, a two-handed weapon nothing."""
        first = {n["kind"]: n["name"] for n in reversed(names)}
        stays = {}
        for kind, name in first.items():
            r = self.f.try_change(self.worn(OFFHAND, self.gear.blank(OFFHAND, name, LEVEL)))
            stays[kind] = r is not None and not r[0].get("OffhandDropped")
        return [n for n in names if stays[n["kind"]]]

    def usable(self, names):
        """The best base for an empty place: the first one the character has the attributes for."""
        mine = self.f.base[0]
        fits = [n for n in names if all((n["needs"] or {}).get(a, 0) <= mine[a] for a in ("Str", "Dex", "Int"))]
        return (fits or names or [{"name": None}])[0]["name"]

    def modifiers(self, slot, name=None, level=LEVEL):
        """What can be crafted there, with what each modifier does alone on an otherwise empty item."""
        worn = plain(self.gear.worn(slot)) if slot in self.slots() else None
        names = plain(self.gear.names(slot)) if slot in self.slots() else []
        if slot == OFFHAND and not (names := self.staying(names)): raise ValueError("Your weapon needs both hands, so nothing fits in your off-hand.")
        name = name or (worn and worn["base"] in {n["name"] for n in names} and worn["base"]) or self.usable(names)
        w, f = self.base(slot, name, level), self.f
        found = self.families(w)
        empty, *each = f.try_all([self.worn(slot, w.text([])), *(self.worn(slot, w.text([Affix(ms[0])])) for ms in found.values())])
        if empty is None or empty[0].get("OffhandDropped"): raise ValueError(f"{name} does not fit there. Pick a base from the list.")
        reader, before, out = Reader(f), summary(empty), []
        for (id_, ms), r in zip(found.items(), each):
            if r is None: continue
            out.append({"id": id_, "side": ms[0].side, "text": show(ms[0]), "tiers": [{"id": m.id, "text": show(m), "level": m.level} for m in ms],
                        "after": summary(r), "score": score(r, empty, f.goal), "unread": any(reader.unread(l) for l in ms[0].lines),
                        "spirit": max(0, round(r[0]["SpiritUnreserved"] - empty[0]["SpiritUnreserved"])) if "Spirit" in show(ms[0]) else 0,
                        "special": {"Desecrated": "from bones only", "Alloy": "from an alloy only"}.get(ms[0].source)})
        return {"slot": slot, "named": self.named(slot), "base": name, "level": level, "bases": [n["name"] for n in names], "before": before,
                "limit": 2 if w.item.jewel else 3, "modifiers": sorted(out, key=lambda m: (-m["score"], m["text"]))}

    def plan(self, slot, name, level, wanted, need, prices):
        """wanted: [(id of the lowest tier that is good enough, must it be there)]. (Craft, the finished item tried on, search for it)"""
        if not 1 <= len(wanted) <= MOST: raise ValueError(f"Pick 1 to {MOST} modifiers.")
        w = self.base(slot, name, level)
        wants, tiers = [], {m.id: ms for ms in self.families(w).values() for m in ms}
        for id_, must in wanted:
            if id_ not in tiers: raise ValueError("One of the modifiers cannot be on this base.")
            ms = tiers[id_]
            wants.append(Want(tuple(ms[:[m.id for m in ms].index(id_) + 1]), bool(must)))
        groups = [(x.side, x.group) for x in wants]
        for x in wants:
            if groups.count((x.side, x.group)) > 1: raise ValueError(f'An item can have only one of its kind: "{x.name}" and another one you picked exclude each other.')
        need = max(min(need or len(wants), len(wants)), sum(x.must for x in wants))
        most = 2 if w.item.jewel else 3
        for side in ("Prefix", "Suffix"):
            musts = sum(x.side == side for x in wants if x.must or need == len(wants))
            if musts > most: raise ValueError(f"An item has room for {most} {side.lower()}es, and you want {musts}.")
        c = craft(w, wants, need, prices)
        sure = [x for x in wants if x.must]
        shown = (sure + [x for x in wants if not x.must])[:max(need, len(sure))]  # what a finished item has for certain, or one example of it
        item = self.tried(slot, w.text([Affix(x.lowest) for x in shown]), prices)
        state = c.planner.state("RARE", [(wants.index(x), 0) for x in shown])
        return c, item, link(c.planner, state, prices.league, finished=True)


def bare(line):
    return NUMBER.sub("#", line).lower()


def tidy(text):
    """An item as PoB reads it: the game's and the trade site's copies, without anything that is only decoration."""
    if len(text) > LONGEST: raise ValueError("That is too long for one item. Copy a single item.")
    rows = [re.sub(r"\s+", " ", l).strip() for l in text.replace("\r", "").split("\n")]
    rows = [l for l in rows if l and not l.startswith(("Item Class:", "{ ")) and not re.match(r"~(b/o|price)|Note:|Asking Price|Fee:", l, re.I)]
    count = sum(l.lower().startswith("rarity:") for l in rows)
    if count > 1: raise ValueError("That is more than one item. Paste one at a time.")
    if "Unidentified" in rows: raise ValueError("That item is unidentified, so nobody knows its modifiers yet.")
    rows = [l for l in rows if not re.fullmatch(r"(Str|Dex|Int|Strength|Dexterity|Intelligence): \d+.*|Requires:? .*", l)]
    if not count: raise ValueError('That is not an item. A copied item has a line starting with "Rarity:".')
    return "\n".join(rows)
