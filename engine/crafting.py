"""Crafting odds and a simulator over item states. The rules and their sources are in docs/crafting.md.

Which modifiers an item can get is exact (Path of Building's data: tags, level, one per family). How often each
turns up is not known: the game files no longer hold the weights. So every chance that depends on which modifier
appears takes a `model`; MODELS lists the assumptions, and the spread between them shows how much to trust it.
Chances that only depend on how many modifiers there are (what an Annulment hits) are exact.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from math import ceil, log

SIDES = ("Prefix", "Suffix")
TIERS = ("", "Greater ", "Perfect ")
# Minimum modifier level of the plain, Greater and Perfect version.
FLOORS = {"transmute": (0, 44, 70), "augment": (0, 44, 70), "regal": (0, 35, 50), "exalt": (0, 35, 50),
          "chaos": (0, 35, 50), "forgemark": (0, 35, 50), "bone": (0, 0, 40)}
MODELS = {"equal": "every modifier tier an item can get is equally likely",
          "rare tops": "each tier is half as likely as the tier below it",
          "families": "every kind of modifier is equally likely, however many tiers it has"}
REVEALED = 3       # choices shown for a desecrated modifier
# How many of them are desecrated-only, where the item has any: a player's count of 563 ring reveals, as cited by
# exiledesk.com/en/blog/desecration-weights. {0: 1.0} would mean ordinary modifiers only.
EXCLUSIVE = {1: 0.85, 2: 0.14, 3: 0.01}
CORRUPTIONS = ("nothing", "reroll", "enchant", "special")  # Vaal Orb; odds unpublished, taken as equal


@dataclass(frozen=True)
class Mod:
    id: str
    side: str
    group: str
    level: int
    lines: tuple
    tags: frozenset = frozenset()
    source: str = "Item"      # Item | Desecrated | Bloodmarked | Corruption
    hashes: tuple = ()        # (trade stat id, line)
    listed: bool = False      # PoB knows it as an affix of this base, not just as text


@dataclass(frozen=True)
class Affix:
    mod: Mod
    fractured: bool = False
    crafted: bool = False
    desecrated: bool = False


@dataclass(frozen=True)
class Item:
    level: int
    rarity: str = "NORMAL"
    affixes: tuple = ()
    jewel: bool = False
    corrupted: bool = False
    enchant: Mod = None

    def limit(self, side=None):
        return {"NORMAL": 0, "MAGIC": 1, "RARE": 2 if self.jewel else 3}[self.rarity]

    def count(self, side):
        return sum(a.mod.side == side for a in self.affixes)

    def open(self, side=None):
        """Sides with room for another modifier."""
        return [s for s in ([side] if side else SIDES) if self.count(s) < self.limit()]

    def has(self, flag):
        return any(getattr(a, flag) for a in self.affixes)


class Illegal(ValueError):
    pass


# -- which modifier appears --

def family_weights(mods, model="equal"):
    """{mod: weight} before anything about the item is considered."""
    families = defaultdict(list)
    for m in mods: families[m.side, m.group].append(m)
    out = {}
    for group in families.values():
        levels = sorted({m.level for m in group})
        for m in group:
            out[m] = {"equal": 1.0, "rare tops": 0.5 ** levels.index(m.level), "families": 1 / len(group)}[model]
    return out


def legal(mods, level, floor=0):
    """Modifiers an item of this level can get. A family with nothing at the floor keeps its best tier."""
    families = defaultdict(list)
    for m in mods:
        if m.level <= level: families[m.side, m.group].append(m)
    out = []
    for group in families.values():
        top = max(m.level for m in group)
        out += [m for m in group if m.level >= min(floor, top)]
    return out


def odds(item, mods, side=None, floor=0, model="equal"):
    """{mod: chance} for the next modifier added to this item."""
    sides, taken = item.open(side), {a.mod.group for a in item.affixes}
    # Weights come from every tier the item level allows, so a floor does not change which tiers are rare.
    weight = family_weights([m for m in mods if m.level <= item.level], model)
    pool = [m for m in legal(mods, item.level, floor) if m.side in sides and m.group not in taken]
    total = sum(weight[m] for m in pool)
    return {m: weight[m] / total for m in pool} if total else {}


def chance_add(item, mods, wanted, **how):
    return sum(p for m, p in odds(item, mods, **how).items() if m in wanted)


def chance_add_two(item, mods, wanted, **how):
    """At least one wanted modifier from two additions (Omen of Greater Exaltation)."""
    total = 0.0
    for m, p in odds(item, mods, **how).items():
        after = replace(item, affixes=item.affixes + (Affix(m),))
        total += p * (1.0 if m in wanted else chance_add(after, mods, wanted, **how))
    return total


def reveal_odds(item, mods, rank, side=None, floor=0, model="equal", options=REVEALED):
    """{mod: chance to end up with it}, taking the best of `options` different families by rank(mod).
    Modifiers ranked None are of no use and left out. mods must include the desecrated-only ones."""
    out = defaultdict(float)
    for here, share, ordinary, only in reveal_pools(item, mods, side, floor, model):
        order = sorted((m for m in [*ordinary, *only] if rank(m) is not None), key=rank, reverse=True)
        before = 0.0
        for n, m in enumerate(order):  # chance that the best option is m = P(none better) - P(none better, nor m)
            now = 1 - reveal_miss(ordinary, only, set(order[:n + 1]), options)
            out[m] += share * (now - before)
            before = now
    return dict(out)


def reveal_pools(item, mods, side=None, floor=0, model="equal"):
    """[(side, chance of it, {ordinary mod: chance}, [desecrated-only mods])]. All options of a reveal are on one side; with
    both free, the side is taken to come up as it does for an Exalted Orb (not confirmed)."""
    ordinary = odds(item, [m for m in mods if m.source != "Desecrated"], side, floor, model)
    taken, out = {a.mod.group for a in item.affixes}, []
    for s in item.open(side):
        mine = {m: p for m, p in ordinary.items() if m.side == s}
        only = [m for m in legal([m for m in mods if m.source == "Desecrated"], item.level, floor) if m.side == s and m.group not in taken]
        if mine or only: out.append((s, sum(mine.values()), mine, only))
    total = sum(share for _, share, _, _ in out)
    return [(s, share / total if total else 1 / len(out), {m: p / share for m, p in mine.items()}, only) for s, share, mine, only in out]


def reveal_miss(ordinary, only, hit, options=REVEALED, sure=()):
    """Chance that no option is in `hit`. ordinary: {option: weight}; only: desecrated-only options, equally likely as nobody
    knows better; sure: those an Abyss lord's omen takes one of."""
    total = 0.0
    wanted = defaultdict(float)
    for m, w in ordinary.items():
        if m in hit: wanted[m.side, m.group] += w
    for n, chance in (EXCLUSIVE if only else {0: 1.0}).items():
        n = min(n, len(only), options)
        first = 1.0
        left, bad, draws = len(only), sum(m in hit for m in only), n
        if sure and n:
            first = 1 - sum(m in hit for m in sure) / len(sure)
            left, draws = left - 1, n - 1
        for k in range(draws): first *= max(0, left - bad - k) / max(1, left - k)
        total += chance * first * (_none(ordinary, wanted, options - n) if ordinary else 1.0)
    return total


def _none(p, hit, options):
    """Chance that none of `options` families drawn without repeats shows a modifier counted in `hit`."""
    families = defaultdict(float)
    for m, x in p.items(): families[m.side, m.group] += x
    pairs = [(w, max(0.0, w - hit.get(f, 0.0))) for f, w in families.items()]  # (weight, weight of what misses)
    def go(start, left, missing, n):
        """start: families not drawn yet. left and missing: their weights added up."""
        if n == 0 or left < 1e-12: return 1.0
        if n == 1: return missing / left
        return sum(m / left * go(start[:i] + start[i + 1:] if n > 2 else start, left - w, missing - m, n - 1)
                   for i, (w, m) in enumerate(start) if m > 0)
    return go(pairs, sum(w for w, _ in pairs), sum(m for _, m in pairs), options)


# -- which modifier goes --

def removable(item, side=None, desecrated_only=False):
    return [a for a in item.affixes if not a.fractured and side in (None, a.mod.side)
            and (a.desecrated or not desecrated_only)]


def chance_remove(item, target, side=None):
    """Exact: every modifier that can go is equally likely to."""
    pool = removable(item, side)
    return 1 / len(pool) if target in pool else 0.0


def lowest(item):
    """What an Omen of Whittling makes a Chaos Orb remove, or None when several tie."""
    pool = sorted(removable(item), key=lambda a: a.mod.level)
    return pool[0] if pool and (len(pool) == 1 or pool[0].mod.level < pool[1].mod.level) else None


def without(item, *gone):
    return replace(item, affixes=tuple(a for a in item.affixes if a not in gone))


# -- repeated attempts --

def attempts(p, confidence=None):
    """Expected number of attempts, or how many give at least this chance of one success."""
    if p <= 0: return float("inf")
    if confidence is None: return 1 / p
    return 1 if p >= confidence else ceil(log(1 - confidence) / log(1 - p) - 1e-9)


def chance_within(p, tries):
    return 1 - (1 - p) ** tries


# -- the methods themselves; each returns the new item --

def _need(ok, why):
    if not ok: raise Illegal(why)


def _usable(item): _need(not item.corrupted, "corrupted items cannot be crafted on")


def add(item, mods, rng, side=None, floor=0, model="equal", **flags):
    p = odds(item, mods, side, floor, model)
    _need(p, "no room or nothing left to add")
    return replace(item, affixes=item.affixes + (Affix(rng.choices(list(p), list(p.values()))[0], **flags),))


def transmute(item, mods, rng, tier=0, **how):
    _usable(item); _need(item.rarity == "NORMAL", "needs a Normal item")
    return add(replace(item, rarity="MAGIC"), mods, rng, floor=FLOORS["transmute"][tier], **how)


def augment(item, mods, rng, tier=0, **how):
    _usable(item); _need(item.rarity == "MAGIC", "needs a Magic item")
    return add(item, mods, rng, floor=FLOORS["augment"][tier], **how)


def regal(item, mods, rng, tier=0, **how):
    _usable(item); _need(item.rarity == "MAGIC", "needs a Magic item")
    return add(replace(item, rarity="RARE"), mods, rng, floor=FLOORS["regal"][tier], **how)


def alchemy(item, mods, rng, **how):
    _usable(item); _need(item.rarity in ("NORMAL", "MAGIC"), "needs a Normal or Magic item")
    item = replace(item, rarity="RARE", affixes=())
    for _ in range(4): item = add(item, mods, rng, **how)
    return item


def exalt(item, mods, rng, tier=0, two=False, **how):
    _usable(item); _need(item.rarity == "RARE", "needs a Rare item")
    item = add(item, mods, rng, floor=FLOORS["exalt"][tier], **how)
    return add(item, mods, rng, floor=FLOORS["exalt"][tier], **how) if two and item.open(how.get("side")) else item


def annul(item, rng, side=None, desecrated_only=False):
    _usable(item)
    pool = removable(item, side, desecrated_only)
    _need(pool, "nothing to remove")
    return without(item, rng.choice(pool))


def chaos(item, mods, rng, tier=0, side=None, whittle=False, **how):
    """side: Omen of Sinistral/Dextral Erasure limits what is removed, not what is added."""
    _usable(item); _need(item.rarity == "RARE", "needs a Rare item")
    pool = removable(item, side)
    _need(pool, "nothing to remove")
    if whittle:
        least = min(a.mod.level for a in pool)
        pool = [a for a in pool if a.mod.level == least]
    return add(without(item, rng.choice(pool)), mods, rng, floor=FLOORS["chaos"][tier], **how)


def essence(item, mod, rng, side=None):
    """Lesser to Greater essences turn Magic into Rare; the rest, alloys and liquid emotions replace a modifier on a Rare."""
    _usable(item); _need(item.rarity in ("MAGIC", "RARE"), "needs a Magic or Rare item")
    _need(not item.has("crafted"), "only one crafted modifier per item")
    if item.rarity == "MAGIC":
        item = replace(item, rarity="RARE")
        _need(mod.group not in {a.mod.group for a in item.affixes}, "already has that kind of modifier")
    else:
        # What goes must leave room for what comes.
        pool = [a for a in removable(item, side) if mod.side in without(item, a).open()
                and mod.group not in {b.mod.group for b in without(item, a).affixes}]
        _need(pool, "nothing it could replace")
        item = without(item, rng.choice(pool))
    return replace(item, affixes=item.affixes + (Affix(mod, crafted=True),))


def desecrate(item, mods, rng, rank, tier=1, side=None, model="equal"):
    """Bone plus the Well of Souls, picking the best option by rank(mod). mods must include the desecrated ones."""
    _usable(item); _need(item.rarity == "RARE", "needs a Rare item")
    _need(not item.has("desecrated"), "already desecrated")
    if not item.open(side): item = without(item, rng.choice(removable(item, side) or [None]))
    seen, options = item, []
    pools = reveal_pools(item, mods, side, FLOORS["bone"][tier], model)
    _need(pools, "nothing to reveal")
    _, _, ordinary, only = rng.choices(pools, [p[1] for p in pools])[0]
    count = rng.choices(list(EXCLUSIVE), list(EXCLUSIVE.values()))[0] if only else 0
    options += rng.sample(only, min(count, len(only)))
    while len(options) < REVEALED:
        p = {m: x for m, x in ordinary.items() if m.group not in {o.group for o in options}}
        if not p: break
        options.append(rng.choices(list(p), list(p.values()))[0])
    _need(options, "nothing to reveal")
    return replace(seen, affixes=seen.affixes + (Affix(max(options, key=rank), desecrated=True),))


def putrefy(item, mods, rng, rank, tier=1, model="equal"):
    """Bone with an Omen of Putrefaction: every place not taken by a fractured modifier gets a choice of three; corrupts."""
    _usable(item); _need(item.rarity == "RARE", "needs a Rare item")
    item = replace(item, affixes=tuple(a for a in item.affixes if a.fractured))
    for side in SIDES:
        while item.open(side):
            item = desecrate(item, mods, rng, rank, tier, side, model)
            item = replace(item, affixes=tuple(replace(a, desecrated=False) for a in item.affixes))
    return replace(item, corrupted=True)


def fracture(item, rng):
    _usable(item); _need(item.rarity == "RARE" and not item.has("fractured"), "needs a Rare item without a fracture")
    pool = [a for a in item.affixes if not a.desecrated]
    _need(len(pool) >= 4, "needs four modifiers that can be fractured")
    hit = rng.choice(pool)
    return replace(item, affixes=tuple(replace(a, fractured=True) if a is hit else a for a in item.affixes))


def reforge(item, marked, mods, rng, tier=1, bloody=None, blood=(), **how):
    """Forgemark the chosen modifiers, then reforge: each becomes a random Fractured one of the same side.
    bloody: the one suffix with a Bloodmark instead, which becomes one of `blood`."""
    _usable(item); _need(not item.has("fractured"), "fractured items cannot be marked")
    _need(marked or bloody, "nothing is marked")
    _need(not any(a.desecrated for a in [*marked, *([bloody] if bloody else [])]), "desecrated modifiers cannot be marked")
    if bloody:
        _need(bloody.mod.side == "Suffix", "Bloodmarks take the place of a suffix")
        item = without(item, bloody)
        item = replace(item, affixes=item.affixes + (Affix(rng.choice([m for m in blood if m.level <= item.level]), fractured=True),))
    _need(tier or item.level <= 64, "plain Forgemarks stop at item level 64")
    item = without(item, *marked)
    for a in marked: item = add(item, mods, rng, side=a.mod.side, floor=FLOORS["forgemark"][tier], fractured=True, **how)
    return item


def vaal(item, mods, enchants, rng, model="equal"):
    """Which outcome is a guess at equal odds; "special" (socket, quality) leaves the modifiers alone."""
    _usable(item)
    what = rng.choice(CORRUPTIONS)
    if what == "reroll":
        for a in rng.sample(removable(item), min(len(removable(item)), rng.randint(1, 3))):
            item = add(without(item, a), mods, rng, side=a.mod.side, model=model)
    if what == "enchant" and enchants: item = replace(item, enchant=rng.choice(enchants))
    return replace(item, corrupted=True), what


def raise_quality(now, most, per_use=1):
    """(quality reached, items used)."""
    uses = max(0, ceil((most - now) / per_use))
    return max(now, most), uses
