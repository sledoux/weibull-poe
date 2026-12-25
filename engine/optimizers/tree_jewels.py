"""Passive tree and jewels: respecs (clusters, both weapon sets, new jewel sockets), rare jewels, unique jewels.

Each node, affix and unique line is first measured alone in PoB. Those numbers only decide which combinations to
build; every combination is then recalculated as a whole, and the search repeats from the best ones because gains
stop adding up once several are taken together.
"""
import re
from collections import Counter, defaultdict
from itertools import combinations, product
from pathlib import Path

from ..changes import Change, Cost, Proposal, register
from ..free_fixes import MIN_SCORE, RISKS, breaks_build, plain, score
from ..trade_links import Exact

NAME = "tree and jewels"
MAX_REFUNDS = 20   # most points a respec may move
PATH = 10          # longest path to a first target
EXTEND = 6         # longest path added to an existing plan
ROUNDS = 3         # times the search restarts from its best respecs
CONTEXT = 120      # best nodes measured again on top of a respec
SMALL, MEDIUM = 1, 2   # PoB's radius numbers
UNKNOWN = dict(likely=None, basis="price unknown")
# With companions or minions PoB scales every shock and ailment by your own bonuses, though theirs are not "you inflict".
INFLICTED = re.compile(r"(Shock|Chill|Ailments).* you inflict", re.I)
CONDITIONS = re.compile(r"haven't been hit|if you've|while you have|when you|recently", re.I)


# -- the "tree" kind of change: (removed ids, ((id, point kind, attribute), ...), ((socket, jewel text), ...)) --

def _lua(finder):
    if not hasattr(finder, "tree_lua"):
        source = Path(__file__).with_suffix(".lua").read_text("utf-8")
        finder.tree_lua = finder.pob.lua.compile(source)(finder.pob.fight)
    return finder.tree_lua


def _table(finder, remove, add, jewels):
    return finder.pob.table({"remove": list(remove), "add": [dict(zip(("id", "mode", "attribute"), a)) for a in add],
                             "jewels": [{"socket": s, "raw": raw} for s, raw in jewels]})


register("tree", lambda f, *args: f.stats(_lua(f)["try"](_table(f, *args))),
         lambda f, *args: _lua(f).apply(_table(f, *args)))


class State:
    """A tree the player could have: point kind of each allocated node, attributes picked, jewels put in."""
    def __init__(self, tree, old=None):
        self.tree = tree
        self.alloc = dict(old.alloc if old else tree.alloc)
        self.attrs = dict(old.attrs) if old else {}
        self.jewels = dict(old.jewels) if old else {}
        self.roots = set(old.roots) if old else set()   # extra class starts

    def but(self, remove=(), add=(), jewels=()):
        s = State(self.tree, self)
        for n in remove:
            del s.alloc[n]; s.attrs.pop(n, None); s.jewels.pop(n, None)
        for n, mode in add:
            s.alloc[n] = mode
            if self.tree.nodes[n]["attribute"]: s.attrs[n] = self.tree.attribute
        s.jewels.update(jewels)
        return s

    def args(self):
        old, new = self.tree.alloc, self.alloc
        nodes = self.tree.nodes
        changed = {n for n in new if n in old and (old[n] != new[n] or self.attrs.get(n, nodes[n]["chosen"]) != nodes[n]["chosen"])}
        remove = sorted([n for n in old if n not in new] + list(changed))
        add = sorted((n, m, self.attrs.get(n, nodes[n]["chosen"])) for n, m in new.items() if n not in old or n in changed)
        return tuple(remove), tuple(add), tuple(sorted(self.jewels.items()))

    def used(self):
        c = Counter(self.alloc[n] for n in self.alloc if self.tree.nodes[n]["takeable"])
        return c[0], [c[1], c[2], c[3]]


class Tree:
    def __init__(self, finder):
        self.f, self.lua = finder, _lua(finder)
        self.nodes = {n["id"]: n for n in plain(self.lua.tree())}
        for n in self.nodes.values():
            n["links"] = [x for x in n["links"] if x in self.nodes]
        self.alloc = {i: n["mode"] for i, n in self.nodes.items() if n["alloc"]}
        self.starts = {i for i in self.alloc if self.nodes[i]["type"] == "ClassStart"}
        self.points, self.set = plain(self.lua.points()), self.lua.weapon_set()
        self.attribute, self.cuts, self.refunds = 1, {}, {}
        self.jewels = {j["socket"]: j for j in plain(self.lua.equipped())}
        self.minions = bool(finder.base[1])
        self.sockets = [s for s, j in self.jewels.items() if not j["basic"] and not j["sinister"]]

    # -- graph --

    def dependents(self, alloc, roots):
        """{node: nodes cut off from the start without it, itself included}"""
        key = frozenset(alloc.items()), frozenset(roots)
        if key in self.cuts: return self.cuts[key]
        out = self.cuts[key] = defaultdict(set)
        for mode in {0} | set(alloc.values()):
            seen, low, clock = {}, {}, [0]
            def visit(v, parent):
                seen[v] = low[v] = clock[0]; clock[0] += 1
                below, own = {v}, {v}
                for u in self.nodes[v]["links"]:
                    if u == parent or alloc.get(u, -1) not in (0, mode): continue
                    if u in seen: low[v] = min(low[v], seen[u]); continue
                    sub = visit(u, v)
                    below |= sub; low[v] = min(low[v], low[u])
                    if low[u] >= seen[v]: own |= sub
                out[v] |= {n for n in own if alloc.get(n, 0) == mode or n == v}
                return below
            for r in self.starts | roots:
                if r not in seen: visit(r, None)
        return out

    def refund(self, state, new, count, mode, loss, banned):
        """Cheapest `count` points of one kind to give back, leaving the nodes in `new` connected."""
        alloc, gone = {n: m for n, m in state.alloc.items() if n not in new}, set()
        keep = {n for v in new for n in self.nodes[v]["links"] if n in alloc and alloc[n] in (0, state.alloc[v])}
        key = frozenset(alloc.items()), count, mode, id(loss), frozenset(keep), frozenset(banned)
        if key not in self.refunds: self.refunds[key] = loss, self.cheapest(alloc, state.roots, count, mode, loss, keep, banned)
        return self.refunds[key][1]

    def cheapest(self, alloc, roots, count, mode, loss, keep, banned):
        gone = set()
        while len(gone) < count:
            best, best_cost = None, None
            for v, cut in self.dependents(alloc, roots).items():
                if len(cut) > count - len(gone) or any(
                        n in keep or n in banned or n not in loss or alloc.get(n) != mode for n in cut):
                    continue
                cost = sum(loss[n] for n in cut) / len(cut)
                if best is None or cost < best_cost: best, best_cost = cut, cost
            if best is None: return None
            gone |= best
            for n in best: del alloc[n]
        return gone

    def paths(self, state, mode, value, longest, sources=None):
        """Best (gain, path) for each reachable node and length. Nodes missing from `value` cannot be taken."""
        layer = {v: (0.0, ()) for v in (sources if sources is not None else self.sources(state, mode))}
        found = []
        for _ in range(longest):
            new = {}
            for v, (gain, path) in layer.items():
                for u in self.nodes[v]["links"]:
                    if u in value and u not in state.alloc and u not in path:
                        total = gain + value[u]
                        if u not in new or total > new[u][0]: new[u] = (total, path + (u,))
            found += new.values()
            layer = new
        return found

    def sources(self, state, mode):
        return [v for v, m in state.alloc.items() if m in (0, mode) and self.nodes[v]["type"] != "AscendClassStart"] + list(state.roots)

    # -- measuring --

    def rate(self, states):
        """[(score, stats)] of each state against the build as it is."""
        changes = [Change("tree", "", s.args()) for s in states]
        return [(score(r, self.f.base, self.f.goal), r) for r in self.f.try_all(changes)]

    def measure(self):
        """What every node is worth alone. The same text is only measured once."""
        base, nodes = State(self), self.nodes
        near, edge = set(self.alloc), list(self.alloc)
        for _ in range(PATH + 2):
            edge = [u for v in edge for u in nodes[v]["links"] if u not in near and not near.add(u)]
        same = defaultdict(list)
        for i, n in nodes.items():
            if n["takeable"] and i not in self.alloc and n["type"] != "Socket" and not n["attribute"] and (i in near or n["type"] == "Notable"):
                same[tuple(n["lines"]), n["type"] == "Keystone"].append(i)
        # Most nodes do nothing for a build, and alike ones are neighbours here: test four at once, then only what counts.
        order = sorted(same, key=lambda k: (k[1], k[0]))
        groups = [order[i:i + 4] for i in range(0, len(order), 4)]
        counts = self.rate([base.but(add=[(same[k][0], 0) for k in g]) for g in groups])
        useful = [k for g, (v, _) in zip(groups, counts) if abs(v) > 1e-9 for k in g]
        idle, same = [i for k in order for i in same[k]], {k: same[k] for k in useful}
        firsts = [ids[0] for ids in same.values()]
        self.removable = [i for i in self.alloc if nodes[i]["takeable"]]
        travel = next((i for i, n in nodes.items() if n["attribute"] and n["takeable"] and i not in self.alloc), None)
        picks = []
        for a in (1, 2, 3) if travel else ():
            s = base.but(add=[(travel, 0)]); s.attrs[travel] = a; picks.append(s)
        rated = self.rate([base.but(add=[(i, 0)]) for i in firsts] + [base.but(remove=[i]) for i in self.removable] + picks)
        values, losses, picks = rated[:len(firsts)], rated[len(firsts):len(firsts) + len(self.removable)], rated[-len(picks):] if picks else []
        self.value = {0: dict.fromkeys(idle, 0.0) | {i: v for (v, _), ids in zip(values, same.values()) for i in ids}}
        self.loss = {i: -v for i, (v, _) in zip(self.removable, losses)}
        self.breaks = {i for i, (_, r) in zip(self.removable, losses) if breaks_build(r, self.f.base)}
        self.touches = {i for i, (_, r) in zip(self.removable, losses) if self.constraint_moves(r)}
        self.doubt = {i: d for i, (_, r) in zip(self.removable, losses) if (d := self.lost(nodes[i], r))}
        self.breaks |= {i for i in self.doubt if nodes[i]["type"] == "Keystone"}  # builds hang on those
        if picks:
            best = max(range(len(picks)), key=lambda i: (picks[i][0], nodes[travel]["chosen"] == i + 1))
            self.attribute = best + 1
            for i, n in nodes.items():
                if n["attribute"] and n["takeable"] and i not in self.alloc: self.value[0][i] = picks[best][0]
        self.unsure = {i for i in self.value[0] if any(self.line_doubts(nodes[i]))}
        # In a weapon set a node counts for that set only: measure the other set, the rest belongs to the main one.
        self.modes = [1, 2] if self.points["cap"] else []
        for other in (m for m in self.modes if m != self.set):
            useful = [ids for ids in same.values() if self.value[0][ids[0]] > 1e-6 and nodes[ids[0]]["type"] != "Keystone"]
            got = self.rate([base.but(add=[(ids[0], other)]) for ids in useful])
            self.value[other] = {**{i: 0.0 for i in self.value[0] if nodes[i]["type"] != "Keystone"}, **{i: v for (v, _), ids in zip(got, useful) for i in ids}}
            self.value[self.set] = {i: self.value[0][i] - v for i, v in self.value[other].items()}

    def constraint_moves(self, new):
        """Does losing this eat into resistances, attributes, Spirit, speed or companion life at all?"""
        for a, b in zip(new[:2], self.f.base[:2]):
            for k, v in b.items():
                if re.search(r"Resist$|^(Str|Dex|Int)$|SpiritUnreserved$|MovementSpeedMod|^AllyLife", k) and a.get(k, 0) < v - 1e-6: return True
        return False

    def lost(self, node, stats):
        if node["type"] == "Socket": return "; ".join(self.jewel_doubts(node["id"])) or None
        if node["unread"] or (not node["attribute"] and not self.f.measured(stats)):
            return "unmeasured"

    # -- respecs --

    def plans(self, state, values, loss, modes, sockets=None, sources=None, seeds=25, only_sockets=False):
        """States worth calculating: good clusters, each paid for in up to three ways."""
        sockets, out = sockets or {}, {}
        cheap = sorted(loss.values())
        for mode in modes:
            value = dict(values[mode])
            if mode == 0: value.update({s: v for s, (v, _) in sockets.items()})
            price = max(1e-5, cheap[len(cheap) // 8] if cheap else 0)  # roughly what a refunded point costs
            net = lambda x: x[0] - price * len(x[1])
            found = [x for x in self.paths(state, mode, value, PATH, sources) if net(x) > 0
                     and (not only_sockets or self.nodes[x[1][-1]]["type"] == "Socket")]
            picked, ends = [], Counter()
            for x in sorted(found, key=net, reverse=True)[:seeds * 20] + sorted(found, key=lambda x: -x[0] / len(x[1]))[:seeds * 20]:
                if ends[x[1][-1]] < 2 and x[1] not in picked and len(picked) < 2 * seeds:
                    ends[x[1][-1]] += 1; picked.append(x[1])
            for path in picked:
                taken = path
                for _ in range(3):
                    grown = state.but(add=[(n, mode) for n in taken], jewels=[(n, sockets[n][1]) for n in taken if n in sockets])
                    for s in self.pay(grown, set(taken), mode, loss):
                        out.setdefault(s.args(), s)
                    more = [x for x in self.paths(grown, mode, value, EXTEND, taken) if net(x) > 0 and len(taken) + len(x[1]) <= MAX_REFUNDS]
                    if not more: break
                    taken += max(more, key=net)[1]
        return list(out.values())

    def pay(self, grown, new, mode, loss):
        """Refund what a grown tree is over budget: measured points only, then points no requirement hangs on, then any."""
        normal, sets = grown.used()
        most, before = max(sets), self.points
        ways = []
        if mode and sets[mode - 1] > before["most"]:
            ways.append((mode, sets[mode - 1] - before["most"]))
        over = normal + most - before["cost_used"]
        if over > 0 and most <= before["cap"]: ways.append((0, over))
        if over <= 0 and most <= before["cap"]: yield grown
        for kind, count in ways:
            for banned in (self.breaks | set(self.doubt), self.touches | set(self.doubt), self.breaks):
                gone = self.refund(grown, new, count, kind, loss, banned)
                if gone: yield grown.but(remove=gone)

    def context(self, state):
        """Measure the promising nodes and every refund again, on top of `state`."""
        new = [i for i in state.alloc if i not in self.alloc]
        removable = [i for i in self.removable if i in state.alloc] + new
        asked, seen = [], set()
        for mode in self.value:
            for i, v in sorted(self.value[mode].items(), key=lambda x: -x[1]):
                if v <= 1e-6 or len([1 for m, _ in asked if m == mode]) >= CONTEXT // len(self.value): break
                text = mode, tuple(self.nodes[i]["lines"])
                if i not in state.alloc and text not in seen: seen.add(text); asked.append((mode, i))
        rated = self.rate([state] + [state.but(add=[(i, m)]) for m, i in asked] + [state.but(remove=[i]) for i in removable])
        now = rated[0][0]
        fresh = {(m, tuple(self.nodes[i]["lines"])): v - now for (m, i), (v, _) in zip(asked, rated[1:])}
        values = {m: {i: fresh.get((m, tuple(self.nodes[i]["lines"])), min(v, 0.0) if self.nodes[i]["type"] != "Normal" else v) for i, v in vs.items()}
                  for m, vs in self.value.items()}
        return values, {i: now - v for i, (v, _) in zip(removable, rated[1 + len(asked):])}

    def good(self, states):
        """[(score, state)] of the legal ones that help, best first."""
        return sorted(((v, s) for s, (v, r) in zip(states, self.rate(states)) if v > 0 and not breaks_build(r, self.f.base)), key=lambda x: -x[0])

    def respecs(self):
        """Best respecs of every size, without buying anything."""
        sure = lambda values: {m: {i: v for i, v in vs.items() if i not in self.unsure} for m, vs in values.items()}
        states = {s.args(): s for vs in (self.value, sure(self.value)) for s in self.plans(State(self), vs, self.loss, [0] + self.modes)}
        found = self.good(list(states.values()))
        frontier, everything = found, list(found)
        for _ in range(ROUNDS):
            starts = []
            for clear in (True, False):  # keep one line of plans free of doubts
                starts += [(s, clear) for _, s in frontier if bool(self.doubts(s)) != clear][:1]
            states = {}
            for s, clear in starts:
                values, loss = self.context(s)
                if clear: values = sure(values)
                for p in self.plans(s, values, loss, [0] + self.modes, seeds=10):
                    if len(p.args()[0]) <= MAX_REFUNDS: states.setdefault(p.args(), p)
            frontier = self.good(list(states.values()))
            everything += frontier
        return sorted(everything, key=lambda x: -x[0])

    def attributes(self, state):
        """The same tree with some attribute nodes set to another attribute."""
        out = []
        now = {i: state.attrs.get(i, self.nodes[i]["chosen"]) for i in state.alloc if self.nodes[i]["attribute"]}
        for old, new in product((1, 2, 3), (1, 2, 3)):
            have = sorted(i for i, a in now.items() if a == old)
            if old != new:
                for k in sorted({k for k in (1, 2, 3, 4, 6, 8, 12, len(have)) if 0 < k <= len(have)}):
                    s = State(self, state); s.attrs.update({i: new for i in have[:k]}); out.append(s)
        return self.good(out)

    # -- describing --

    def jewel_doubts(self, socket):
        """Lines of the jewel in this socket that PoB counts for nothing."""
        return self.jewels.get(socket, {}).get("doubts", [])

    def measure_jewels(self):
        """Doubts about giving up each jewel, and which of its lines the build cannot do without."""
        lines = [(j, i) for j in self.jewels.values() for i in range(len(j["lines"]))]
        rated = self.rate([State(self).but(jewels=[(j["socket"], j["without"][i])]) for j, i in lines])
        for j in self.jewels.values(): j["doubts"], j["needed"] = [], []
        for (j, i), (_, r) in zip(lines, rated):
            line = j["lines"][i]
            if breaks_build(r, self.f.base): j["needed"].append(line)
            elif not self.f.measured(r) and not self.constraint_moves(r) and not self.lua.pointless(line):
                j["doubts"].append(f"PoB doesn't measure \"{line}\" on {j['name']}")

    def line_doubts(self, n):
        for line in n["lines"]:
            if self.minions and INFLICTED.search(line):
                yield f"{n['name']}: PoB also applies \"{line}\" to what your companions or minions inflict"
            if line in n["unread"] or RISKS.search(line) or (n["type"] == "Keystone" and re.search(r"\b(less|cannot|no)\b", line, re.I)):
                yield f"{n['name']}: PoB may not count \"{line}\" fully"
            elif CONDITIONS.search(line):
                yield f"{n['name']} is conditional: \"{line}\""

    def doubts(self, state):
        remove, add, jewels = state.args()
        same = {a[0] for a in add}
        gone = [n for n in remove if n in self.doubt and n not in same]
        out = [self.doubt[n] for n in gone if self.nodes[n]["type"] == "Socket"]
        if names := list(dict.fromkeys(self.nodes[n]["name"] for n in gone if self.nodes[n]["type"] != "Socket")):
            out.append("gives up effects PoB doesn't measure: " + ", ".join(names))
        for n in (self.nodes[a[0]] for a in add if a[0] not in remove and not self.nodes[a[0]]["attribute"]):
            out += self.line_doubts(n)
        for socket, _ in jewels: out += self.jewel_doubts(socket)
        return list(dict.fromkeys(out))

    def title(self, state):
        """What a respec is about: its notables, sockets and keystones."""
        remove, add, _ = state.args()
        new = [a[0] for a in add if a[0] not in remove]
        return ", ".join(sorted(self.nodes[i]["name"] for i in new if self.nodes[i]["type"] != "Normal")) or \
            ", ".join(sorted({self.nodes[i]["name"] for i in new}))

    def proposal(self, state, title=None, how=(), cost=None, doubts=()):
        remove, add, jewels = state.args()
        name = lambda ids: ", ".join(f"{n} x{c}" if c > 1 else n for n, c in Counter(
            "attribute" if self.nodes[i]["attribute"] else self.nodes[i]["name"] for i in ids).items())
        kept = {a[0] for a in add} & set(remove)
        gone, new, steps = [i for i in remove if i not in kept], [a for a in add if a[0] not in kept], []
        kinds = lambda m: "points" if m == 0 else f"weapon set {m} points"
        for m in range(4):
            if ids := [i for i in gone if self.alloc[i] == m]: steps.append(f"Refund {len(ids)} {kinds(m)}: {name(ids)}")
        for m in range(4):
            if ids := [a[0] for a in new if a[1] == m]: steps.append(f"Take {len(ids)} {kinds(m)}: {name(ids)}")
        picks = Counter(a[2] for a in add if a[2])
        if picks: steps.append("Set attribute nodes to: " + ", ".join(f"{('Strength', 'Dexterity', 'Intelligence')[a - 1]} x{c}" for a, c in picks.items()))
        if not title:
            title = f"Respec {max(len(gone), len(new))} points for {self.title(state)}" if new else f"Change {len(kept)} attribute nodes to " + "/".join(
                ("Strength", "Dexterity", "Intelligence")[a - 1] for a in picks)
        lines = lambda ids: [l for i in ids for l in self.nodes[i]["lines"]]
        known = self.doubts(state) + list(dict.fromkeys(doubts))
        if len(jewels) == 1 and not add and not remove:
            change = Change("item", title, (f"Jewel {jewels[0][0]}", jewels[0][1]), doubts=known)
        else:
            change = Change("tree", title, state.args(), lines([a[0] for a in new]), lines(gone), known)
        change.losses = change.losses + [l for s, _ in jewels for l in self.jewels.get(s, {}).get("lines", [])]
        links = [self.exact.link(raw) for _, raw in jewels] if cost and cost.likely is None else []
        return Proposal(NAME, title, [change], cost or Cost(), steps + list(how), links)


class Jewels:
    """Rare and unique jewels for sockets the build has or could reach."""
    def __init__(self, tree):
        self.t, self.lua = tree, tree.lua
        self.affix = {a["id"]: a for a in plain(self.lua.affixes())}
        self.near, self.unread = {}, {}
        everywhere = [i for i, n in tree.nodes.items() if n["type"] == "Socket" and (n["takeable"] or i in tree.sockets)]
        self.everywhere, self.described = everywhere, {}
        self.host = tree.sockets[0] if tree.sockets else everywhere[0]
        self.quality = max((j.get("quality", 0) for j in tree.jewels.values()), default=0)
        self.radius_host = max(everywhere, key=lambda s: min(self.counts(s, SMALL)))

    def counts(self, socket, radius):
        """(small, notable) allocated passives near a socket that count for the main weapon set"""
        if (socket, radius) not in self.near:
            t = self.t
            kinds = Counter(t.nodes[i]["type"] for i in plain(self.lua.radius(socket, radius))
                            if t.alloc.get(i) in (0, t.set) and not t.nodes[i]["attribute"])
            self.near[socket, radius] = kinds["Normal"], kinds["Notable"]
        return self.near[socket, radius]

    def put(self, jewels, state=None):
        """State with jewels in, sockets the player lacks being taken for free (only for measuring)."""
        s = state or State(self.t)
        return s.but(add=[(k, 0) for k, _ in jewels if k not in s.alloc and self.t.nodes[k]["takeable"]], jewels=jewels)

    def rare(self, base, ids, needed=()):
        """(text, catalyst) at average rolls; affixes the build needs count at their best roll."""
        table = self.t.f.pob.table
        return self.lua.rare(base, table(list(ids)), table([1 if i in needed else self.worth.get(i, 0) for i in ids]),
                             table([1 if i in needed else 0.5 for i in ids]), self.quality)

    def measure(self):
        if self.t.minions:
            self.affix = {i: a for i, a in self.affix.items() if not INFLICTED.search(" ".join(a["lines"]))}
        plainly = [a for a in self.affix.values() if not a["bases"][0].startswith("Time-Lost")]
        radius = [a for a in self.affix.values() if a["bases"][0].startswith("Time-Lost") and a["nodeType"]]
        near = self.counts(self.radius_host, SMALL)
        radius = [a for a in radius if near[a["nodeType"] - 1]]
        self.worth = {}
        rated = self.t.rate([self.put([(h, "")]) for h in (self.host, self.radius_host)]
                            + [self.put([(self.host, self.rare(a["bases"][0], [a["id"]])[0])]) for a in plainly]
                            + [self.put([(self.radius_host, self.rare(a["bases"][0], [a["id"]])[0])]) for a in radius])
        for a, (v, _) in zip(plainly, rated[2:]): self.worth[a["id"]] = v - rated[0][0]
        for a, (v, _) in zip(radius, rated[2 + len(plainly):]):
            self.worth[a["id"]] = (v - rated[1][0]) / near[a["nodeType"] - 1]  # per passive in radius

    def combos(self, base, size, socket=None, needed=(), top=10):
        """Best affix sets of this size by what each is worth alone: at most 2 prefixes and 2 suffixes, one per group."""
        lost = base.startswith("Time-Lost")
        out = []
        for radius in (SMALL, MEDIUM) if lost else (None,):
            near = self.counts(socket, radius) if lost else None
            worth = {i: self.worth.get(i, 0) * (near[a["nodeType"] - 1] if near and a["nodeType"] else 1)
                     for i, a in self.affix.items() if base in a["bases"] and i in self.worth}
            pool = []
            for kind in ("Prefix", "Suffix"):
                mine = sorted((i for i in worth if self.affix[i]["type"] == kind), key=lambda i: -worth[i])
                pool += [i for i in mine[:7] if worth[i] > 1e-6] + [i for i in mine[7:] if i in needed]
            pool = list(dict.fromkeys(pool + [i for i in needed if i in worth]))
            upgrade = ("JewelRadiusMediumSize",) if radius == MEDIUM else ()
            for ids in combinations(pool, size - len(upgrade)):
                ids = ids + upgrade
                kinds = Counter(self.affix[i]["type"] for i in ids)
                if max(kinds.values()) <= 2 and len({self.affix[i]["group"] for i in ids}) == size:
                    out.append((sum(worth.get(i, 0) for i in ids), ids))
        out.sort(key=lambda x: -x[0])
        safe = [x for x in out if set(needed) <= set(x[1])]
        return list(dict.fromkeys(out[:top] + safe[:top]))

    def wanted(self, base, ids, catalyst, needed=()):
        mana = any("taken from Mana" in l for i in ids for l in self.affix[i]["lines"])
        out = [f"Look for a rare {base} with these {len(ids)} modifiers (average rolls assumed):"]
        out += [f"  {self.affix[i]['type'].lower()}: {' / '.join(self.affix[i]['lines'])}"
                + (" - close to the top roll, as your current jewel: the build relies on it" if i in needed else "") for i in ids]
        if catalyst: out.append(f"Then raise its quality to {self.quality}% with {catalyst} Catalysts, as on your current jewels")
        if mana: out.append("Damage taken from Mana only helps while you have Mana left; PoB assumes it is full")
        return out

    def needed(self, socket):
        """Affixes of the jewel in this socket that the build leans on (a resistance, say)."""
        j = self.t.jewels[socket]
        mine = [i for i in re.findall(r"^(?:Prefix|Suffix): (?:\{[^}]*\})*(\w+)", j.get("raw") or "", re.M) if i in self.affix]
        text = lambda line: re.sub(r"[-+\d.()]+", "#", line)
        return tuple(i for i in mine if any(text(l) == text(x) for l in self.affix[i]["lines"] for x in j["needed"]))

    def stand_in(self, socket):
        """[(other socket, rare for it)] keeping everything the build needs from both jewels, or [] if none is needed."""
        if not self.needed(socket): return []
        out = []
        for other in self.t.jewels:
            if other == socket: continue
            needed = tuple(dict.fromkeys(self.needed(socket) + self.needed(other)))
            options = [(v, base, ids) for base in ("Ruby", "Emerald", "Sapphire") for v, ids in self.combos(base, 4, other, needed) if set(needed) <= set(ids)]
            for _, base, ids in sorted(options, key=lambda x: -x[0])[:2]:
                raw, catalyst = self.rare(base, ids, needed)
                self.described[raw] = self.wanted(base, ids, catalyst, needed)
                out.append((other, raw))
        return out

    def rares(self):
        """Best 2, 3 and 4 modifier rare for each socket. Also remembers the best one for a new socket."""
        t, trials = self.t, []
        bases = [b for b in sorted({b for a in self.affix.values() for b in a["bases"]})]
        for socket, j in t.jewels.items():
            needed = self.needed(socket)
            for base, size in product(bases, (2, 3, 4)):
                if base.startswith("Time-Lost") and (j["basic"] or j["sinister"]): continue
                trials += [(socket, base, size, ids, needed) for _, ids in self.combos(base, size, socket, needed)]
        made = [self.rare(b, ids, needed) for _, b, _, ids, needed in trials]
        best = {}
        for (socket, base, size, ids, needed), (raw, catalyst), (v, r) in zip(trials, made, t.rate([self.put([(x[0], m[0])]) for x, m in zip(trials, made)])):
            if v > 0 and not breaks_build(r, t.f.base) and v > best.get((socket, size), (0,))[0]:
                best[socket, size] = v, base, ids, raw, catalyst, needed
        out = []
        for (socket, size), (_, base, ids, raw, catalyst, needed) in best.items():
            old = t.jewels[socket].get("name")
            where = f"Replace {old}" if old else "Fill your empty jewel socket"
            out.append(t.proposal(State(t).but(jewels=[(socket, raw)]), f"{where} with a {size}-modifier {base}",
                                  self.wanted(base, ids, catalyst, needed), Cost(**UNKNOWN)))
        return out

    def for_new_sockets(self):
        """{socket: (score, jewel text)} with an attainable 3-modifier rare in every socket the build does not have."""
        trials = []
        for s in self.everywhere:
            if s in self.t.alloc: continue
            for base in sorted({b for a in self.affix.values() for b in a["bases"]}):
                trials += [(s, base, ids) for _, ids in self.combos(base, 3, s, top=1)]
        made = [self.rare(base, ids) for _, base, ids in trials]
        # Without a radius the place does not matter: measure those once.
        place = [(raw, s if base.startswith("Time-Lost") else None) for (s, base, _), (raw, _) in zip(trials, made)]
        first = {k: i for i, k in reversed(list(enumerate(place)))}
        got = dict(zip(first, self.t.rate([self.put([(trials[i][0], made[i][0])]) for i in first.values()])))
        rated = [got[k] for k in place]
        best = {}
        for (s, base, ids), (raw, catalyst), (v, _) in zip(trials, made, rated):
            self.described[raw] = self.wanted(base, ids, catalyst)
            if v > best.get(s, (0,))[0]: best[s] = v, raw
        return best

    # -- uniques --

    def text(self, u, lines):
        return "\n".join(["Rarity: UNIQUE", u["name"], u["base"]] + ([f"Limited to: {u['limit']}"] if u["limit"] else [])
                         + ([f"Radius: {u['radius']}"] if u["radius"] else []) + ["Implicits: 0"] + list(lines) + (["Corrupted"] if u["corrupted"] else []))

    def choices(self, u, worth):
        """Most promising sets of variable lines a unique can have."""
        options = [o for o in u["options"] if worth.get(o["line"], 0) > 1e-9]
        groups = sorted({g for o in u["options"] for g in o["groups"]})
        if not groups: return [()]
        if groups == [0]:
            need = 2 if u["name"] == "Megalomaniac" else u["picks"]  # some copies have only two notables
            kind = lambda o: o["name"].split()[0] if o["name"].startswith(("Prefix ", "Suffix ")) else o["name"]
            best = [o for _, g in _by(options, lambda o: kind(o) if kind(o) in ("Prefix", "Suffix") else "") for o in sorted(g, key=lambda o: -worth[o["line"]])[:7]]
            sets = [c for c in combinations(best, min(need, len(best))) if max(Counter(kind(o) for o in c).values(), default=0) <= 2]
        else:
            per = [sorted((o for o in options if g in o["groups"]), key=lambda o: -worth[o["line"]])[:4] or [None] for g in groups]
            # A price that must be paid is a group too: take the mildest when none of them helps.
            for i, g in enumerate(groups):
                if per[i] == [None]: per[i] = sorted((o for o in u["options"] if g in o["groups"]), key=lambda o: -worth.get(o["line"], 0))[:3] or [None]
            sets = [tuple(o for o in c if o) for c in product(*per)]
            sets = [c for c in sets if len({o["line"] for o in c}) == len(c)]
        return sorted(sets, key=lambda c: -sum(worth.get(o["line"], 0) for o in c))[:6]

    def uniques(self, spare, reach=()):
        """Every unique jewel PoB knows, in every socket. `spare` is a rare for sockets a unique opens, `reach` trees with one more socket."""
        t, base = self.t, State(self.t)
        if not t.sockets: return []
        skills = set(plain(self.lua.skills()))
        names = {n["name"]: t.value[0][i] for i, n in t.nodes.items() if i in t.value[0] and n["type"] == "Notable"}
        found, singles = [], []
        listed = plain(self.lua.uniques())
        for u in listed:
            if u["timeless"]: self.unread[u["name"]] = ["PoB does not calculate what it turns passives into"]; continue
            u["worth"] = {}
            for o in u["options"]:
                if m := re.fullmatch(r"Allocates (.+)", o["line"]): u["worth"][o["line"]] = names.get(m[1], 0)
                elif m := re.search(r"to Level of all (.+) Skills", o["line"]):
                    if m[1] in skills: singles.append((u, o))
                elif m := re.match(r"Allocates (\d) Sinister Jewel", o["line"]): u["worth"][o["line"]] = int(m[1])
                elif o["read"] and not self.leaps(u, o): singles.append((u, o))
        spots = [(u, o, s) for u, o in singles for s in (t.sockets if u["radius"] else t.sockets[:1])]
        empty = {s: v for s, (v, _) in zip(t.sockets, t.rate([base.but(jewels=[(s, "")]) for s in t.sockets]))}
        for (u, o, s), (v, _) in zip(spots, t.rate([base.but(jewels=[(s, self.text(u, [o["line"]]))]) for u, o, s in spots])):
            u["worth"][o["line"]] = max(u["worth"].get(o["line"], -1), v - empty[s])
        trials = []
        for u in listed:
            if u["timeless"]: continue
            if any(self.leaps(u, o) for o in u["options"]) or "Passives in Radius can be Allocated" in "\n".join(u["fixed"]):
                trials += self.leap_plans(u, empty); continue
            for lines in self.choices(u, u["worth"]):
                raw = self.text(u, u["fixed"] + [o["line"] for o in lines])
                for s in t.sockets:
                    jewels = [(s, raw)]
                    text = "\n".join(u["fixed"] + [o["line"] for o in lines])
                    if m := re.search(r"Allocates (\d) Sinister Jewel sockets", text):
                        jewels += [(x, spare) for x in plain(self.lua.sinister(int(m[1])))] if spare else []
                    trials.append((u, lines, base.but(jewels=jewels)))
                if "per socketed" in raw and len(t.sockets) > 1:
                    trials.append((u, lines, base.but(jewels=[(s, raw) for s in t.sockets[:u["limit"] or 9]])))
        trials += self.other_starts(listed)
        rated = t.rate([s for _, _, s in trials])
        # Often the unique itself is fine but the jewel it replaces was needed: let another socket take that over.
        extra, tried = [], Counter()
        spares = {s: self.stand_in(s) for s in t.sockets}
        for (u, lines, s), (v, r) in sorted(zip(trials, rated), key=lambda x: -x[1][0]):
            put = [k for k in s.jewels if k in spares]
            if v > 0 and len(put) == 1 and breaks_build(r, t.f.base) and tried[u["name"]] < 6:
                tried[u["name"]] += 1
                extra += [(u, lines, s.but(jewels=[x])) for x in spares[put[0]] if x[0] in s.alloc]
        # Or it goes in a socket the player does not have yet.
        top = {}
        for (u, lines, s), (v, _) in zip(trials, rated):
            if len(s.jewels) == 1 and s.args()[0] == () and not u["radius"] and v > top.get(u["name"], (0,))[0]: top[u["name"]] = v, u, lines, *s.jewels.values()
        extra += [(u, lines, s.but(jewels=[(k, raw) for k in list(s.jewels)[:1]])) for _, u, lines, raw in top.values() for s in reach]
        trials += extra
        rated += t.rate([s for _, _, s in extra])
        best = {}
        for (u, lines, s), (v, r) in zip(trials, rated):
            if v > 0 and t.doubts(s): v = max(1e-6, v - 0.01)  # a clean way to fit it in is worth a little
            if v > 0 and not breaks_build(r, t.f.base) and v > best.get(u["name"], (0,))[0]: best[u["name"]] = v, u, lines, s
        for _, u, lines, s in best.values():
            text = u["fixed"] + [o["line"] for o in lines]
            named = {n["name"]: n for n in t.nodes.values() if n["type"] in ("Notable", "Keystone")}
            doubts = list(t.line_doubts({"name": u["name"], "type": "Unique", "lines": text, "unread": u["unread"]}))
            for l in text:
                if n := named.get(l.removeprefix("Allocates ")): doubts += t.line_doubts(n)
            socket = next(k for k, raw in s.jewels.items() if u["name"] in raw)
            old = t.jewels.get(socket, {}).get("name")
            how = [f"Socket {u['name']} ({u['base']}) " + (f"in place of {old}" if old else "in your empty socket" if socket in t.alloc else "in the new socket") + ":"] + [f"  {l}" for l in text]
            how += [l for raw in s.jewels.values() for l in (["And in your other sockets:"] if raw in self.described else []) + self.described.get(raw, [])]
            ranked = sorted((o for o in u["options"] if u["worth"].get(o["line"], 0) > 1e-4), key=lambda o: -u["worth"][o["line"]])[:8]
            if len(ranked) > len(lines): how.append("Its best lines for you, in order: " + "; ".join(o["line"] for o in ranked))
            found.append(t.proposal(s, f"Unique jewel: {u['name']}" + (f" ({', '.join(o['name'] for o in lines)})" if lines else ""), how, Cost(**UNKNOWN), doubts))
        return found

    def leaps(self, u, option):
        return "without being connected" in option["line"] or option["line"].startswith("Only affects Passives in")

    def leap_plans(self, u, empty):
        """Jewels that let passives be taken without a path to them: the best nodes in their radius, paid with refunds."""
        t, out = self.t, []
        zones = []
        for o in u["options"]:
            raw = self.text(u, u["fixed"] + [o["line"]])
            if m := re.search(r"radius of (.+) can be Allocated", o["line"]):
                key, index = self.lua.keystone(m[1]), self.lua.radius_of(raw)
                if key: zones.append((o, raw, max(empty, key=empty.get), plain(self.lua.radius(key, index))))
            else:
                zones += [(o, raw, s, plain(self.lua.radius(s, self.lua.radius_of(raw)))) for s in t.sockets]
        plans = []
        for o, raw, s, ids in zones:
            best = sorted((i for i in ids if i in t.value[0] and i not in t.alloc and t.value[0][i] > 1e-4 and not t.nodes[i]["attribute"]
                           and t.nodes[i]["type"] != "Keystone"), key=lambda i: -t.value[0][i])
            for k in {min(k, len(best)) for k in (2, 4, 6, 9)} - {0}:
                gain = sum(t.value[0][i] for i in best[:k]) + empty[s]
                plans.append((gain, k, o, raw, s, best[:k]))
        for _, k, o, raw, s, ids in sorted(plans, key=lambda p: -p[0])[:12]:
            grown = State(t).but(add=[(i, 0) for i in ids], jewels=[(s, raw)])
            out += [(u, (o,), x) for x in t.pay(grown, set(ids) | {s}, 0, t.loss) if s in x.alloc]
        return out

    def other_starts(self, listed):
        """Split Personality: paths that begin at another class's start."""
        t, out = self.t, []
        for u in listed:
            for o in u["options"]:
                m = re.search(r"Allocate Passive Skills from the (\w+)'s starting point", o["line"])
                start = m and self.lua.class_start(m[1])
                if not start or start in t.starts or start not in t.nodes: continue
                s = State(t).but(jewels=[(t.sockets[0], self.text(u, u["fixed"] + [o["line"]]))]); s.roots.add(start)
                loss = {i: v for i, v in t.loss.items() if i != t.sockets[0]}
                out += [(u, (o,), x) for x in t.plans(s, t.value, loss, [0], sources=[start], seeds=2)]
        return out


def _by(items, key):
    groups = defaultdict(list)
    for x in items: groups[key(x)].append(x)
    return groups.items()


def propose(finder, options):
    """Best first. options["notes"] receives what PoB cannot judge at all."""
    t = Tree(finder)
    t.exact = options.get("exact") or Exact(finder.pob, options.get("league") or "Standard")
    normal, sets = State(t).used()
    t.points["cost_used"] = normal + max(sets)
    t.measure_jewels()
    t.measure()
    out = []

    # Respecs: the best few of each size, with and without doubts, then the attributes on top.
    respecs, base = t.respecs(), State(t)
    for v, s in t.attributes(base)[:2]: out.append(t.proposal(s))
    for clear in (True, False):
        least, mine = 0, [(v, s) for v, s in respecs if bool(t.doubts(s)) != clear]
        for low, high in ((1, 3), (4, 7), (8, 12), (13, MAX_REFUNDS)):
            fits = [x for x in mine if low <= len(x[1].args()[1]) <= high and x[0] > least + MIN_SCORE]  # more points must gain more
            if not fits: continue
            least = fits[0][0]
            shortest = min((x for x in fits if x[0] > least - 1e-4), key=lambda x: len(x[1].args()[1]))
            rest = [x for x in fits if t.title(x[1]) != t.title(shortest[1])]
            out += [t.proposal(s) for _, s in [shortest] + rest[:1]]
    if respecs:
        for v, s in t.attributes(respecs[0][1])[:1]: out.append(t.proposal(s))

    if any(n["type"] == "Socket" for n in t.nodes.values()):
        j = Jewels(t)
        j.measure()
        out += j.rares()
        new = j.for_new_sockets()
        reach = t.good(t.plans(base, t.value, t.loss, [0], sockets=new, only_sockets=True))
        for clear in (True, False):
            for _, s in [x for x in reach if bool(t.doubts(x[1])) != clear][:3]:
                bought = [l for raw in s.jewels.values() for l in j.described.get(raw, [])]
                many = len(s.jewels)
                out.append(t.proposal(s, f"{len(s.args()[1])} points to {many} more jewel socket{'s' * (many > 1)}, with a 3-modifier rare" + " in each" * (many > 1),
                                      bought, Cost(**UNKNOWN)))
        spare = max((x for x in new.values() if "Time-Lost" not in x[1]), default=(0, None))[1]
        single = [s for _, s in reach if len(s.jewels) == 1]
        out += j.uniques(spare, [s for s in single if not t.doubts(s)][:2] + [s for s in single if t.doubts(s)][:2])
        options.setdefault("notes", []).extend(f"{name}: {'; '.join(why)}" for name, why in j.unread.items())

    # PoB's own tree rules have the last word.
    seen, legal = set(), []
    for p in finder.judge(out):
        key = p.changes[0].kind, p.changes[0].args
        if p.score >= MIN_SCORE and key not in seen and finder.together(p.changes) is not None:
            seen.add(key); legal.append(p)
    return legal
