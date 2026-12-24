# Weibull

*Every build breaks at its weakest link.*

Waloddi Weibull was a Swedish engineer who studied why things break. His insight: a chain is only as strong as its
weakest link. Your build is too. Weibull finds that link, then the best way to strengthen it on your budget.

Weibull is a local tool for Path of Exile 2, and a work in progress.

Every number comes from [Path of Building (PoE2)](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2)'s
own calculation engine, run headless and read-only from your existing install.

## Status

- [x] Load a Path of Building export and reproduce its stats
- [x] What-if calculations for one or several items at once
- [x] Free fixes: passives, support gems, runes, item quality
- [x] Whole-fight damage: every companion, Rage, ailment and Parry uptimes worked out from the build
- [x] Specialists that each propose upgrades: tree and jewels, gear and uniques, skills and supports, crafting
- [x] A crafting planner (`scripts/craft.py`): cheapest recipe, average cost, and which bases are worth buying
- [x] An advisor that compares them all and picks the best plan for a budget
- [ ] Budget planner
- [ ] Comparison against a build you choose

## Setup (Windows)

Needs Python 3.13 and Path of Building (PoE2) 0.27.0. Set `POB_DIR` if PoB is not in its default folder.

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Export your character from PoB, save the code in a text file, then:

```
mkdir builds
.venv\Scripts\python scripts\extract_code.py code.txt builds\MyChar.xml
.venv\Scripts\python scripts\verify_import.py builds\MyChar.xml
```

Then look for improvements that need no new gear (takes under a minute):

```
.venv\Scripts\python scripts\free_fixes.py builds\MyChar.xml --goal balanced
```

Goals are `offense`, `balanced` and `defense`. Changes that give up something Path of Building doesn't measure are
listed separately as "Your call".

Damage is a long boss fight. `--parry-every 8` sets how often you parry and mark, in seconds, for builds that do.
`--opener` judges the first parry window only: one parry, Rage and ailments starting from nothing, then burst.

To compare everything within a budget (in Divine Orbs, at today's poe.ninja rate):

```
.venv\Scripts\python scripts\advise.py builds\MyChar.xml --budget 5 --budget 100 --opener
```

`verify_import.py` currently expects a companion/minion build. The tests need a build at `builds/SaneSpirit.xml`,
which is not included.

## Credits

`engine/pob_headless` contains two files from Path of Building Community (MIT, see the licence there).

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
