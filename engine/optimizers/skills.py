"""Skills and supports: whole support sets, extra sockets, gem upgrades, other skills and other beasts.

One kind of change, "skills", whose argument is a tuple of edits; engine/skills.lua lists them and does the work.
"""
import re
from pathlib import Path

from ..changes import Change, Cost, Proposal, register
from ..free_fixes import LOSES, MIN_SCORE, RISKS, breaks_build, plain, score

NAME = "skills"
LUA = Path(__file__).resolve().parent.parent / "skills.lua"
MAX_SUPPORTS = 5
SKILL_SLOTS = 9   # skill gems a character can have, not counting skills granted by gear or the tree
POOL = 10         # supports per skill that are combined with each other
LINEAGE_POOL = 4
WIDTH = 2         # support sets of each class carried into the next round
ROUNDS = 4
TOUGH = 0.97      # a companion may lose this much staying power before it is worth a warning
# Support stats that PoB counts as if they always happened.
ASSUMED = re.compile(r"_if_|_while_(?!not_at_maximum_rage)|_when_|recently|trigger|explosion|explode|implosion|consum|reflected")
KILLS = re.compile(r"killing blow|when you kill|on kill|minions? kills?", re.I)  # damage that needs kills does nothing to a boss
ORBS = {3: "Lesser Jeweller's Orb", 4: "Greater Jeweller's Orb", 5: "Perfect Jeweller's Orb"}


def lua(finder):
    if not hasattr(finder, "skills_lua"):
        finder.skills_lua = finder.pob.lua.compile(LUA.read_text("utf-8"))(finder.pob.fight)
    return finder.skills_lua


def _try(finder, edits):
    return finder.stats(lua(finder)["try"](finder.pob.table(edits)))


def _apply(finder, edits):
    return bool(lua(finder).apply(finder.pob.table(edits)))


register("skills", _try, _apply)


def names(gems):
    return ", ".join(g["name"] for g in gems)


def unknown(what="price unknown"):
    return Cost(likely=None, basis=what)


def support_step(s):
    if s["lineage"]:
        return f"Buy the Lineage Support \"{s['name']}\" (rare drop, often expensive; you can only use one of each)"
    tier = f" (tier {s['tier']} support)" if s["tier"] else ""
    return f"Get {s['name']}: engrave it from an Uncut Support Gem{tier} or buy it"


class Search:
    def __init__(self, finder):
        self.f, self.seen = finder, {}
        found = plain(lua(finder).describe())
        self.groups, self.attributes = found["groups"], found["attributes"]
        for g in self.groups:
            g["current"], g["options"] = g["current"] or [], [o for o in g["options"] or [] if not KILLS.search(o["description"] or "")]
        self.base = _try(finder, ())
        self.colours = [sum(s["colour"] == c for g in self.groups for s in g["current"]) for c in (1, 2, 3)]

    def run(self, edits):
        """Stats for each tuple of edits; every one is calculated once."""
        new = [e for e in dict.fromkeys(edits) if e not in self.seen]
        self.seen.update(zip(new, self.f.try_all([Change("skills", "", (e,)) for e in new])))
        return [self.seen[e] for e in edits]

    def gain(self, stats):
        return score(stats, self.base, self.f.goal)

    def broken(self, stats):
        cost, mana = stats[0].get("TotalEHPManaCost", 0), self.f.base[0].get("ManaUnreserved", 0)
        return breaks_build(stats, self.base) or cost > max(mana, self.base[0].get("TotalEHPManaCost", 0))

    def warnings(self, stats):
        """What the score does not show although PoB calculates it: companions that die sooner, skills that cost more."""
        out = []
        for g in self.groups:
            keep = [stats[0][k] / self.base[0][k] for k in (f"AllyTotalEHP{g['group']}", f"AllyWeakestTotalEHP{g['group']}")
                    if self.base[0].get(k) and k in stats[0]]
            if keep and min(keep) < TOUGH:
                out.append(f"{g['skill']} can take about {1 - min(keep):.0%} less damage before it dies (not part of the score)")
        old, new = (s[0].get("TotalEHPManaCost", 0) for s in (self.base, stats))
        if new > 1.15 * old:
            out.append(f"your main skill costs {new:.0f} Mana instead of {old:.0f}")
        return out

    # -- support sets --

    def legal(self, g, chosen):
        used, labels = set(), set()
        for s in chosen:
            if s["name"] in labels or used & set(s["families"]):
                return False
            labels.add(s["name"]); used |= set(s["families"])
        elsewhere = {s["name"] for o in self.groups if o is not g for s in o["current"] if s["lineage"]}
        if labels & elsewhere:
            return False
        for c, have, total in zip((1, 2, 3), self.attributes, self.colours):
            after = total + sum(s["colour"] == c for s in chosen) - sum(s["colour"] == c for s in g["current"])
            if 5 * after > max(have, 5 * total):  # each support asks for 5 more of its colour's attribute
                return False
        return len(chosen) <= MAX_SUPPORTS

    def edit(self, g, chosen):
        return (("supports", g["group"], g["id"], tuple(s["id"] for s in chosen)),)

    def lost(self, g):
        """{support id: why giving it up is a judgement call}"""
        out = {}
        for s, stats in zip(g["current"], self.run([self.edit(g, [x for x in g["current"] if x is not s]) for s in g["current"]])):
            if not self.f.measured(stats) or LOSES.search(s["description"] or ""):
                out[s["id"]] = f"PoB's numbers miss part of what {s['name']} does: {s['description']}"
        return out

    def set_doubts(self, g, chosen, lost):
        new, old = {s["id"] for s in chosen}, {s["id"] for s in g["current"]}
        return ([lost[s["id"]] for s in g["current"] if s["id"] in lost and s["id"] not in new]
                + [f"{s['name']} has a downside the numbers may miss: {s['description']}" for s in chosen
                   if s["id"] not in old and RISKS.search(s["description"] or "")]
                + [f"PoB assumes the condition of {s['name']} is always met, so this gain is the most you could get: {s['description']}" for s in chosen
                   if s["id"] not in old and ASSUMED.search(s["stats"])]
                + [f"the Rage from {s['name']} only lasts while you keep hitting with {g['skill']}, and PoB counts it all the time" for s in chosen
                   if s["id"] not in old and s["name"].startswith("Rage") and not (g["counted"] or g["main"])])

    def supports(self, g):
        """Best support sets for one skill, and the best extra support if it can get another socket."""
        current = g["current"]
        ids = {s["id"] for s in current}
        others = [s for s in g["options"] if s["id"] not in ids]
        added = self.run([self.edit(g, current + [s]) for s in others])
        lost = self.lost(g)
        if g["counted"] or g["main"]:
            ranked = sorted(zip(others, added), key=lambda x: (self.broken(x[1]), -round(self.gain(x[1]), 4), -x[0]["tier"]))
        else:  # a skill that only helps others: most supports change nothing PoB calculates
            ranked = sorted(((s, r) for s, r in zip(others, added) if self.gain(r) > 1e-6), key=lambda x: -self.gain(x[1]))
        out = self.extra_socket(g, ranked, lost) if len(current) < MAX_SUPPORTS else []
        if not current or not ranked:
            return out
        pool, families = list(current), set()
        for lineage, size in ((False, POOL), (True, LINEAGE_POOL)):
            count = 0
            for s, _ in ranked:
                family = (lineage, *(s["families"] or [s["name"]])[:1])
                if s["lineage"] == lineage and count < size and family not in families:
                    families.add(family); pool.append(s); count += 1

        states, frontier = {}, [tuple(current)]
        for _ in range(ROUNDS):
            trial = {}
            for state in frontier:
                for i in range(len(state)):
                    for s in pool:
                        chosen = state[:i] + (s,) + state[i + 1:]
                        key = frozenset(x["id"] for x in chosen)
                        rare = [x for x in chosen if x["lineage"] and x["id"] not in ids]
                        if key not in states and key not in trial and len(rare) < 2 and s not in state and self.legal(g, chosen):
                            trial[key] = (chosen, rare[0]["name"] if rare else None)
            if not trial:
                break
            for (key, (chosen, rare)), stats in zip(trial.items(), self.run([self.edit(g, c) for c, _ in trial.values()])):
                value = -1e9 if self.broken(stats) else self.gain(stats) - MIN_SCORE * len(key - ids)
                states[key] = (value, chosen, rare, self.set_doubts(g, chosen, lost), self.warnings(stats))
            best = self.best_sets(states.values())  # sets already tried are not tried again, so this settles
            frontier = list({id(x): x[1] for some in best for x in some[:WIDTH] if x[0] > -1e9}.values())

        clean, sturdy, free, rare = self.best_sets(states.values())
        picks = clean[:1]
        for some in (sturdy, free):  # each step up in doubts has to bring something
            if some and (not picks or some[0][0] > picks[-1][0] + MIN_SCORE):
                picks = picks + some[:1]
        plain_best = max((p[0] for p in picks), default=0)
        for name in dict.fromkeys(x[2] for x in rare):
            picks += [x for x in rare if x[2] == name and x[0] > plain_best][:1]
        return out + [self.set_proposal(g, *p[:3], p[3] + p[4]) for p in picks if p[0] > 0]

    @staticmethod
    def best_sets(states):
        """Best first: sets without doubts, sets that keep companions alive, any set, sets with a new lineage support."""
        ordered = sorted(states, key=lambda x: -x[0])
        # a doubt has to be worth something, or the set without it is the better lineage proposal
        rare = sorted((x for x in ordered if x[2]), key=lambda x: -x[0] + (0.02 if x[3] or x[4] else 0))
        usual = [x for x in ordered if not x[2]]
        return [x for x in usual if not x[3] and not x[4]], [x for x in usual if not x[4]], usual, rare

    def set_proposal(self, g, _, chosen, rare, doubts):
        new = [s for s in chosen if s not in g["current"]]
        old = [s for s in g["current"] if s not in chosen]
        title = f"{g['skill']}: replace {names(old)} with {names(new)}"
        how = [support_step(s) for s in new] + [f"Take out {names(old)} and socket {names(new)} in {g['skill']}"]
        change = Change("skills", title, (self.edit(g, chosen),), [s["description"] for s in new], [s["description"] for s in old], doubts)
        return Proposal(NAME, ("Lineage support: " if rare else "") + title, [change],
                        unknown("price unknown; lineage supports are rare and often expensive" if rare else "price unknown"), how)

    def extra_socket(self, g, ranked, lost):
        for s, stats in ranked:
            chosen = g["current"] + [s]
            if s["lineage"] or self.broken(stats) or not self.legal(g, chosen):
                continue
            if self.gain(stats) < MIN_SCORE:
                break
            orb = ORBS.get(len(chosen))
            title = f"{g['skill']}: add {s['name']}" + (f" in a new socket ({orb})" if orb else "")
            how = [f"Use a {orb} on {g['skill']} for support socket {len(chosen)}; not needed if it already has an empty one"] if orb else []
            doubts = self.set_doubts(g, chosen, lost) + self.warnings(stats)
            if g["granted"] and orb:
                doubts.append(f"{g['skill']} is granted by your gear or tree: check that the orb can be used on it")
            change = Change("skills", title, (self.edit(g, chosen),), [s["description"]], [], doubts)
            return [Proposal(NAME, title, [change], unknown(), how + [support_step(s), f"Socket {s['name']} in {g['skill']}"])]
        return []

    # -- gem level and quality --

    def upgrades(self):
        out = []
        for g in self.groups:
            if g["granted"] or g["corrupted"] or not g["bestLevel"]:
                continue
            if g["bestLevel"] > g["level"]:
                uncut = f"Uncut {'Spirit' if g['reserves'] else 'Skill'} Gem (Level {g['bestLevel']})"
                stop = f" (level 20 needs more {g['blocked']})" if g.get("blocked") else ""
                out.append((g, g["bestLevel"], g["quality"], f"{g['skill']}: raise the gem from level {g['level']} to {g['bestLevel']}{stop}",
                            f"Use an {uncut} on {g['skill']}"))
            if g["quality"] < 20:
                out.append((g, g["level"], 20, f"{g['skill']}: raise the gem's quality from {g['quality']}% to 20%",
                            f"Use Gemcutter's Prisms on {g['skill']} until it has 20% quality"))
        edits = [(("gem", g["group"], g["id"], level, quality),) for g, level, quality, _, _ in out]
        return [Proposal(NAME, title, [Change("skills", title, (e,), doubts=self.warnings(r))], unknown(), [how])
                for (_, _, _, title, how), e, r in zip(out, edits, self.run(edits)) if self.gain(r) > 0]

    # -- other skills and beasts --

    def skills(self, limit=12):
        found = plain(lua(self.f).skills())
        add = lambda s: ("add", s["id"], s["level"], 0)
        alone = self.run([(add(s),) for s in found])
        useful = sorted(((s, r) for s, r in zip(found, alone) if self.gain(r) >= MIN_SCORE), key=lambda x: -self.gain(x[1]))[:limit]
        mine = [g for g in self.groups if not g["granted"]]
        spare = [g for g in mine if not g["counted"] and not g["main"]]
        options = [(s, None, (add(s),)) for s, _ in useful] if len(mine) < SKILL_SLOTS else []
        options += [(s, g, (("remove", g["group"], g["id"]), add(s))) for s, _ in useful for g in spare]
        best = {}
        for (s, g, edit), stats in zip(options, self.run([e for _, _, e in options])):
            value = self.gain(stats) - (MIN_SCORE if g else 0)
            if not self.broken(stats) and value > best.get(s["id"], (0,))[0]:
                best[s["id"]] = (value, s, g, edit, stats)
        out = []
        for _, s, g, edit, stats in sorted(best.values(), key=lambda x: -x[0])[:5]:
            title = f"Replace {g['skill']} with {s['name']} (level {s['level']})" if g else f"Add {s['name']} (level {s['level']})"
            doubts = [f"PoB counts {s['name']} as active all the time and its conditions as met: {s['description']}"]
            if g:
                doubts.append(f"you give up {g['skill']}, and PoB may not measure all it does: {g['description']}")
            how = [f"Cut {s['name']} from an Uncut {'Spirit' if s['reserves'] else 'Skill'} Gem (Level {s['level']}) or buy it"]
            how += [f"Take out {g['skill']} and put {s['name']} in its place"] if g else []
            out.append(Proposal(NAME, title, [Change("skills", title, (edit,), [s["description"]], [g["description"]] if g else [],
                                                     doubts + self.warnings(stats))], unknown(), how))
        return out

    def beasts(self):
        companions = [g for g in self.groups if g.get("beast") and g["counted"]]
        if not companions:
            return []
        used = {g["beast"] for g in companions}
        options = [(g, b) for g in companions for b in plain(lua(self.f).beasts()) if b["id"] not in used]
        edits = [(("beast", g["group"], g["id"], b["id"]),) for g, b in options]
        ranked = sorted(((self.gain(r), g, b, e, r) for (g, b), e, r in zip(options, edits, self.run(edits)) if not self.broken(r)),
                        key=lambda x: -x[0])
        out, count, seen = [], {}, set()
        for gain, g, b, edit, stats in ranked:
            if gain < MIN_SCORE or count.get(g["group"], 0) == 2 or (g["group"], b["name"]) in seen:
                continue
            seen.add((g["group"], b["name"]))
            count[g["group"]] = count.get(g["group"], 0) + 1
            title = f"{g['skill']}: use a {b['name']} instead"
            doubts = ["PoB counts only the new beast's first attack, not its other abilities, reach or behaviour",
                      "you also give up the old beast's other abilities and the modifiers it was tamed with"] + self.warnings(stats)
            how = [f"Tame a {b['name']} (found in {b['where']}) with Tame Beast, or buy one with useful modifiers",
                   f"Raise it to gem level {g['level']} and quality {g['quality']}%, and move the supports over"]
            out.append(Proposal(NAME, title, [Change("skills", title, (edit,), doubts=doubts)], unknown(), how))
        return out


def propose(finder, options=None):
    """options: "only" = names of the skills whose supports to look at (default all)."""
    s, only = Search(finder), (options or {}).get("only")
    found = [p for g in s.groups if not only or g["skill"] in only for p in s.supports(g)] + s.upgrades() + s.skills() + s.beasts()
    return [p for p in finder.judge(found) if p.score >= MIN_SCORE]
