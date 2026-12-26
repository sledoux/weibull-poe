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
- [x] Comparison with builds you copy, such as top players' on poe.ninja, trying their choices on yours
- [x] Try on any item you copy, and plan a craft for any slot, on the page
- [x] A page in your browser for all of this, set up by double-clicking one file

## Get started (Windows)

1. Install [Path of Building (PoE2)](https://pathofbuilding.community/) and [Python 3.13](https://www.python.org/downloads/).
2. On this page press **Code**, then **Download ZIP**, and unpack it anywhere.
3. Double-click `Weibull.bat`. The first time, it sets itself up; then Weibull opens in your browser.
4. Paste your Path of Building code and press **Find upgrades**, or add other players' codes and press **Compare**.

On the same page you can also:

- say **what usually kills you** (one big hit or many quick ones, and the kind of damage), so upgrades aim at that;
- **test an item**: paste one you copied in the game or on the trade site to see what it does for your build;
- **craft an item**: pick a slot, see which modifiers help your build most, choose the ones you want, and get the cheapest
  way to make it, what it costs on average and in a bad run, and what a finished one should cost to be the better deal.
  Crafting odds are community estimates; the game does not publish them.

Everything runs on your computer and your builds are never uploaded; only item prices, crafting odds and the newest
patch number are downloaded (from poe.ninja and PoE2DB). Weibull was checked
with Path of Building 0.27.0. Set `POB_DIR` if yours is not in its default folder.

## Command line

The scripts below do the same and more. Without `Weibull.bat`, set up with:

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

An item without a public price never enters the plan. You get the few searches that could change it, each with what the
item is worth at most, and `--price "KEY=3.8 div"` (or the box on the page) tells Weibull what you saw. Prices you enter
count for three days. Weibull never visits the trade site itself: its [rules](https://www.pathofexile.com/developer/docs)
do not allow programs to.

To compare with top builds, paste the Path of Building codes of a few characters like yours (from poe.ninja or a guide)
on the page, which saves them in `builds/top`, then:

```
.venv\Scripts\python scripts\compare.py builds\MyChar.xml --opener
```

It shows damage and defences side by side against the same enemy, which of the two you lag behind in, what most of them
use and you don't, and what each of their items, passives and supports would do on your build. You do the copying:
poe.ninja [does not allow](https://poe.ninja/docs/api) other programs to read its builds, so Weibull never does.

`verify_import.py` currently expects a companion/minion build.

## Tests

`scripts\run_tests.py` runs everything in parallel; add names to run a part. Most tests need a build at
`builds/SaneSpirit.xml`, which is not included. `test_compare` and `test_server` only use the
made-up builds in `tests/data`.

## Credits

`engine/pob_headless` contains two files from Path of Building Community (MIT, see the licence there).

This product isn't affiliated with or endorsed by Grinding Gear Games in any way.
