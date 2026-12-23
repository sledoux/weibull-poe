"""Compare our headless numbers with those PoB saved in the export, then time item swaps."""
import re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.pob import Pob
xml = Path(sys.argv[1]).resolve().read_bytes()
t = time.perf_counter(); pob = Pob(); print(f"engine start {time.perf_counter()-t:.2f}s")
t = time.perf_counter(); player, minion = pob.load(xml); print(f"load build   {time.perf_counter()-t:.2f}s")
text = xml.decode()
bad = same = missing = 0
for tag, got in (("PlayerStat", player), ("MinionStat", minion)):
    for k, v in dict(re.findall(rf'<{tag} stat="([^"]+)" value="([^"]+)"', text)).items():
        if k not in got:
            missing += float(v) != 0
            if float(v): print("  not output:", tag, k, v)
            continue
        if abs(got[k] - float(v)) <= 1e-6 * max(1, abs(float(v))): same += 1
        else: bad += 1; print(f"  DIFF {tag} {k}: export {v} ours {got[k]}")
print(f"match {same}, differ {bad}, nonzero not output {missing}")
bp, bm, _ = pob.equip()
def row(name, r):
    p, m, dropped = r
    pct = lambda new, old: 100 * (new / old - 1)
    print(f"{name:22} minion DPS {pct(m['CombinedDPS'], bm['CombinedDPS']):+7.2f}%  EHP {pct(p['TotalEHP'], bp['TotalEHP']):+7.2f}%"
          f"  phys hit {pct(p['PhysicalMaximumHitTaken'], bp['PhysicalMaximumHitTaken']):+6.2f}%{'  (off-hand illegal, removed)' if dropped else ''}")
slots = ["Weapon 1","Weapon 2","Helmet","Body Armour","Gloves","Boots","Amulet","Ring 1","Ring 2","Belt"]
for s in slots: row("remove " + s, pob.equip({s: None}))
n = 30; raw = pob.item("Helmet"); t = time.perf_counter()
for _ in range(n): pob.equip({"Helmet": raw})
print(f"swap: {(time.perf_counter()-t)/n*1000:.0f} ms each")
