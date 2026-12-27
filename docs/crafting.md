# Crafting in Path of Exile 2

Researched on 2026-12-23, for the league *Conquerors of Wraeclast*: 1.0.0 (11/12 December 2026), 1.0.0c (16/17 December)
and 1.0.1 (23/24 December; sources differ by a day). Path of Building 0.27.0, which supplies the modifiers, is from
20 December and does not have the 1.0.1 changes.

The official patch notes page could not be read automatically, so the rules come from mirrors, a database and guides.
**Confirmed** means item text on [PoE2DB][db] or [its omen page][omen], or a rule that a source linked beside it states.
**One source** and **Not confirmed** mean what they say.

## Odds

- **How often each modifier appears is not published, and is no longer in the game files** ([PoE2DB][weights],
  [Craft of Exile][coe]). PoB's 1 and 0 only say whether a modifier can appear. Community estimates come from trade
  listings and from Early Access recombinators, so they may not fit 1.0.
- The weights are certainly not equal: 1.0.1 made cast speed on rings and amulets appear 25% more often, for example
  ([1.0.1 notes][p101]).
- **PoE2DB does show community estimates** in the "Modifiers Calc" table of most item pages ([sceptres](https://poe2db.tw/us/Sceptres#ModifiersCalc)),
  measured with recombinators by Krakenbul ([PoE2DB][weights]). `engine/weights.py` reads them for the planner (`scripts/craft.py`).
  Jewels, desecrated modifiers and three-attribute armour only show a placeholder: the armour borrows from the other
  pages of its slot, jewels fall back to equal odds.
- The older specialist in `engine/optimizers/crafting.py` does not use them yet: it assumes every legal modifier tier is equally
  likely, and shows how the answer moves if each tier is half as likely as the one below, or every kind of modifier is equally
  likely. High tiers are usually rarer than that, so **treat its chances as optimistic**.
- Which modifier is *removed* or *fractured* is taken as equally likely among those that qualify. This is how "random
  modifier" in the item text is read; given that, the arithmetic is exact.

## Item rules

| Rule | Status |
|---|---|
| Magic: 1 prefix, 1 suffix. Rare: 3 and 3. Rare jewels: 2 and 2 | Confirmed ([guide][mythras]; jewels from PoB) |
| One modifier per family; modifier level at most the item level | PoB data |
| One crafted modifier per item (essence, alloy, emotion); the rune *Astrid's Creativity* allows a second | Confirmed ([guide][allcraft], [guide][rbess]) |
| One desecrated modifier per item, except on jewels with Unstable Desecration | Confirmed ([PoE2DB][desec]) |
| Corrupted items cannot be crafted on, apart from the few corruption currencies | Confirmed ([PoE2DB][db]) |
| Quality can never go above 50% (was 40%); 20% is the normal maximum | Confirmed ([guide][getrekt], [guide][mythras]) |
| There is no Orb of Scouring or Alteration: a bad Rare cannot be reset | Confirmed ([guide][getrekt], [guide][rb]) |

## Orbs

Item text from [PoE2DB][db] unless another source is named.

| Method | What it does | Needs | Risk | Odds | Status |
|---|---|---|---|---|---|
| Transmutation, Greater, Perfect | Normal to Magic with 1 modifier; minimum modifier level 0 / 44 / 70 | Normal | none | unpublished | Confirmed |
| Augmentation, Greater, Perfect | Adds a modifier; 0 / 44 / 70 | Magic with room | fills the place | unpublished | Confirmed |
| Regal, Greater, Perfect | Magic to Rare, adds 1; 0 / 35 / 50 | Magic | fills a place | unpublished | Confirmed |
| Alchemy | Rare with 4 new modifiers; old ones are lost | Normal or Magic | loses Magic modifiers | unpublished | Confirmed |
| Exalted, Greater, Perfect | Adds a modifier; 0 / 35 / 50 | Rare with room | fills the place | unpublished | Confirmed |
| Chaos, Greater, Perfect | Removes a random modifier, adds one; 0 / 35 / 50 | Rare | **may remove a good one** | unpublished | Confirmed |
| Annulment | Removes a random modifier | Magic, Rare | **may remove a good one** | 1 in n | Confirmed |
| Divine | Rerolls the numbers | does not change fractured ones ([guide][rb]) | numbers can drop | unpublished | Confirmed |
| Fracturing | Locks a random modifier | Rare with 4 fracturable modifiers and no fracture; desecrated ones do not count ([guide][rb]) | **may lock a bad one** | 1 in n | Confirmed |
| Chance | Turns Normal into a Unique, or destroys it | Normal | **destroys the item** | unpublished | Confirmed |
| Vaal | Corrupts: nothing, 1-3 modifiers replaced, an enchantment, or a special result (socket, or quality on wands and staves). Jewels can gain or lose a modifier | not corrupted | **can ruin it, and ends crafting** | unpublished | Outcomes from [Maxroll][vaal]. The simulator takes them as equal, which is **not confirmed** |
| Hinekora's Lock | Shows the result of the next currency | | none | certain | Confirmed |
| Mirror of Kalandra | Copies an item | | | certain | Confirmed |

A minimum modifier level does not shut out families whose best tier is below it: they appear at their best tier.
**One source** ([guide][rb]).

## Essences, alloys and emotions

| Method | What it does | Needs | Risk | Status |
|---|---|---|---|---|
| Lesser, normal, Greater essence | Magic to Rare with a certain modifier | Magic | none | Confirmed ([guide][mythras], [guide][rb]) |
| Perfect essence; Hysteria, Delirium, Horror, Insanity, Abyss, Breach | Removes a random modifier, adds a certain one | Rare | **may remove a good one** | Confirmed (same) |
| Essence of the Breach | As above; +20% maximum quality on a ring or amulet, now a *Fractured* modifier | Rare | also ends Forgemarking | Confirmed ([guide][mythras], [guide][opiest]) |
| Alloys (13) | As a Perfect essence, with their own modifiers | Rare | **may remove a good one** | Confirmed ([PoE2DB][db]). PoB does not link them to modifiers; the planner reads them from PoE2DB |
| Liquid Emotions | The same for Rare jewels. Three of them also anoint an amulet | Rare jewel | **may remove a good one** | Confirmed ([guide][mythras], [guide][rb]) |
| Fluxes | Turn one elemental resistance into another, or into chaos | | loses that resistance | One source ([guide][mythras]); not modelled |

If a full item must make room for a prefix, the simulator lets only a prefix go. **Not confirmed**, but nothing else fits.
Patch 1.0.1 added *Essence of the Sanguar* and *Bloodbound Essence*; whether they craft anything was not found.

## Desecration (bones)

- Adds an unrevealed modifier to a Rare; on a full item a random modifier goes first ([PoE2DB][desec]). At the Well of Souls you
  choose one of three options ([guide][rb]). Confirmed.
- Jawbone: weapons, quivers. Rib: armour. Collarbone: amulets, rings, belts. Cranium: jewels. Confirmed (same).
- Gnawed: item level 64 at most. Preserved: no limit. Ancient: modifier level 40 or more. Confirmed (same).
- What the three options are, as the planner and simulator take it (`EXCLUSIVE` and `reveal_pools` in `engine/crafting.py`):
  - Ordinary modifiers come with their usual weights. At least one option is a desecrated-only modifier if the item can have one
    on that side: exactly one in 85% of reveals, two in 14%, three in 1%, from a player's count of 563 ring reveals cited by
    [ExileDesk](https://exiledesk.com/en/blog/desecration-weights/). **Second-hand, rings only**; other items are taken to behave alike.
  - Which desecrated-only modifier appears is unknown. PoE2DB shows 1 for all of them, a placeholder, so they are taken as equally
    likely. The same count suggests they are not (rings: Strength and Dexterity 11.8%, Cooldown Recovery Rate 1.2%).
  - All options are on one side; with both free it comes up as for an Exalted Orb. **Not confirmed.**
  - `scripts/craft.py --plain-reveals` assumes ordinary modifiers only, as some players report. The search from plain bases in
    `engine/optimizers/crafting.py` still draws from both kinds alike.
- With a prefix or suffix omen on a full item, Weibull assumes the modifier removed is on that side. **Not confirmed.**
- Using craniums on a jewel again and again has a growing chance to destroy it. Confirmed ([PoE2DB][desec]).
- An Altered Collarbone has a chance of "otherworldly" modifiers; not modelled.

## Forgemarks and reforging (new in 1.0)

- Put a Forgemark on a modifier **you choose**, on an item you are not wearing, then reforge it at Varric's Reforging Bench: the
  mark becomes a random *Fractured* modifier from the ordinary pool. Confirmed ([glossary][forge], [guide][bench]).
- Any number of marks, but none on an item with a Fractured modifier, so **an item can be reforged only once**: mark
  everything unwanted first. Desecrated modifiers cannot be marked. Confirmed ([glossary][forge], [guide][opiest]).
- Minimum modifier level: Greater 35, Perfect 50. Confirmed ([glossary][forge], [guide][mythras]).
- Plain marks work up to item level 64. Confirmed ([guide][opiest], [guide][playera]).
- On a full item the result must be on the same side as what it replaces. **Implied, not stated** ([guide][playera]).

| Item | Plain | Greater | Perfect | Upgrading (item level 35 at most) |
|---|---|---|---|---|
| Weapon, quiver | Crimson Iron | Sanguine Iron | Sovereign Iron | Sanguar Resin |
| Armour, belt | Scarlet Hide | Incurable Hide | Undying Hide | Sanguar Thread |
| Amulet, ring | Vermilion Gold | Auric Gold | Eternal Gold | Sanguar Oil |
| Jewel | | Raw Bloodstone (minimum level not confirmed; sources differ on whether it is Greater or plain) | | |

An Upgrading mark raises the chosen modifier by one tier. It only suits the campaign, so Weibull does not propose it.

A **Bloodvial** puts a Bloodmark on a suffix. It behaves like a Forgemark ([PoE2DB](https://poe2db.tw/us/Bloodmarks)), so it is reforged together
with any Forgemarks, only one fits on an item, and none can go on an item that already has a Fractured modifier. A vial
finish therefore rules out fracturing or reforging earlier, and needs a useless suffix that is not desecrated.

**Bloodvials** replace a chosen *suffix* with a Bloodmarked one, once per item: Komaki (weapons, quivers), Eldra (armour, belts),
Rithva (amulets, rings), Sevira (amulets, belts; its item text also mentions rings). Confirmed ([PoE2DB][eldra],
[guide][opiest]). PoB has these modifiers, but spells the tag for sceptres differently, so sceptres are left out.

## Omens

All from the item text on [PoE2DB][omen]. Each changes the next matching currency and is then used up.

| Currency | Omens |
|---|---|
| Alchemy | Sinistral / Dextral Alchemy: as many prefixes / suffixes as possible |
| Regal | Sinistral / Dextral Coronation: adds a prefix / suffix. Homogenising Coronation: same type as one it has |
| Exalted | Sinistral / Dextral Exaltation: prefix / suffix. Greater: adds two. Homogenising: same type. Catalysing: uses up catalyst quality to favour that type |
| Chaos | Sinistral / Dextral Erasure: *removes* a prefix / suffix. Whittling: removes the lowest-level modifier |
| Annulment | Sinistral / Dextral: prefix / suffix. Greater: removes two. Light: only desecrated |
| Perfect and corrupted essences, alloys | Sinistral / Dextral Crystallisation: removes a prefix / suffix |
| Bones | Sinistral / Dextral Necromancy: prefix / suffix. Abyssal Echoes: reroll the options once. Sovereign / Liege / Blackblooded: a certain Ulaman / Amanamu / Kurgal modifier (weapons, rings, amulets; not belts). Putrefaction: replaces everything with up to 6 and corrupts |
| Divine | Blessed: implicits only. Sanctification: sanctifies a Rare, multiplying its values by 0.78 to 1.22 ([guide][mythras]), which ends most crafting |
| Vaal | Corruption: never "nothing" |
| Chance | Chance: does not destroy the item. Ancients: random Unique of that class |

poe.ninja listed no price on the research date for the Alchemy, Coronation and Homogenising omens, Corruption and Greater
Annulment, so they may not be obtainable. **Not confirmed.**

## Quality, catalysts and sockets

| Method | What it does | Risk | Status |
|---|---|---|---|
| Whetstone, Scrap, Etcher, Bauble | Quality on weapons, armour, wands/staves/sceptres, flasks | none | Confirmed ([PoE2DB][db]). How much per use on a Rare is **not confirmed**; costs assume 1% |
| Catalysts; Refined ones for jewels | Quality that strengthens one type of modifier, on rings, amulets and jewels | replaces another quality type | Confirmed ([PoE2DB][db]); same note on amounts |
| Vaal Infusers | Up to 10% above the maximum | **chance to corrupt, unpublished** | Confirmed ([PoE2DB][db]); not proposed |
| Artificer's Orb | Adds a socket for runes | none | Confirmed ([PoE2DB][db]). The limits used (2 on body armour and two-handed weapons, otherwise 1) are **not confirmed** for 1.0 |
| Runes, soul cores, idols | Fill a socket | | Confirmed ([guide][rb]) |

## Others

- **Corruption currencies**: Orbs of Sacrifice upgrade a corruption enchantment and remove a random modifier ([PoE2DB][db]); the
  Architect's Orb changes a corrupted item or destroys it (50/50 according to [Maxroll][vaal]). Not modelled.
- **Runeforging** (Verisium) turns certain bases and Uniques into Runeforged or Runemastered versions (PoB data). Not modelled.
- **Genesis Tree** (Breach) makes jewellery with modifiers PoB marks as its own, such as minion damage on rings. Weibull leaves them
  out of ordinary crafting. **Not confirmed** beyond PoB's data.
- **Recombinator**: removed in 0.5 according to one source ([Mobalytics][mob]).

## Putrefaction

An Omen of Putrefaction always fills the item to its maximum number of modifiers, and a Fractured one stays
([wiki](https://www.poe2wiki.net/wiki/Omen_of_Putrefaction)). The planner lets you choose one of three for each, then the item is corrupted.

## The planner

`scripts/craft.py` finds the cheapest currency to use in every state an item can be in, by policy iteration over those states
(`engine/planner.py`). `tests/test_planner.py` compares it with cases worked out by hand and with the separate simulator in
`engine/crafting.py`, which plays its plans on whole items. Both share the rules in this file, so a wrong rule would fool both:
`scripts/craft_log.py` compares it with real crafts.

## Prices

From poe.ninja's [public economy endpoints][ninja], refreshed at most every four hours. No source of prices was found for plain bases
or for Rare items: plain bases get a stated allowance, and Rare items have an unknown price and a trade search to open.

[db]: https://poe2db.tw/us/Stackable_Currency
[omen]: https://poe2db.tw/us/Omen
[weights]: https://poe2db.tw/us/weightings
[desec]: https://poe2db.tw/us/Desecrated_Modifiers
[eldra]: https://poe2db.tw/us/Bloodvial_of_Eldra
[coe]: https://www.craftofexile.com/weightings?game=poe2
[p101]: https://www.poe2way.com/patch-notes/1.0.1/en
[mythras]: https://gamertagmythras.com/blog/path-of-exile-2/path-of-exile-2-crafting-guide
[getrekt]: https://www.getrekt.com/news/poe2-crafting-currency-basics-1-0/
[rb]: https://rankedboost.com/path-of-exile-2/crafting/currency/
[rbess]: https://rankedboost.com/path-of-exile-2/crafting/essences/
[allcraft]: https://allthings.how/path-of-exile-2-crafting-guide/
[bench]: https://allthings.how/path-of-exile-2-reforging-bench/
[opiest]: https://opiest.com/guides/poe-2-reforging-forgemarks-bloodvials-guide/
[playera]: https://www.playera.com/blog/poe-2-reforging-guide
[forge]: https://poe2k.com/db/glossary/forgemarks
[vaal]: https://maxroll.gg/poe2/resources/corruption-outcomes
[mob]: https://mobalytics.gg/poe-2/guides/crafting-expedition
[ninja]: https://poe.ninja/docs/api
