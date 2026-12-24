"""Usage: run_tests.py [name ...]   Runs every test class in its own process, several at once, slowest first.

Names filter by file or class. Same tests as `python -m unittest discover tests`, in a fraction of the time."""
import ast, json, os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TIMES = ROOT / "cache" / "test-times.json"  # how long each class took last time, to start the slowest first
CORES = os.cpu_count() or 2
JOBS = max(1, min(6, CORES // 3))
HELPERS = max(1, min(3, CORES // JOBS))     # engine workers per class, so everything together fits the machine
FIRST = 2                                   # this many of the slowest classes decide the total, so they get two more


def classes():
    for path in sorted((ROOT / "tests").glob("test_*.py")):
        for node in ast.parse(path.read_text("utf-8")).body:
            if isinstance(node, ast.ClassDef) and any(isinstance(f, ast.FunctionDef) and f.name.startswith("test") for f in node.body):
                yield f"{path.stem}.{node.name}"


def run(name, helpers):
    start = time.perf_counter()
    r = subprocess.run([sys.executable, "-m", "unittest", name], cwd=ROOT / "tests", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env={**os.environ, "WEIBULL_WORKERS": str(helpers)})
    seconds = time.perf_counter() - start
    count = next((l for l in r.stderr.splitlines() if l.startswith("Ran ")), "Ran nothing")
    ok = r.returncode == 0 and not count.startswith(("Ran 0", "Ran nothing"))
    print(f"{'ok  ' if ok else 'FAIL'} {name:45} {count}", flush=True)
    if not ok: print(r.stdout[-3000:] + r.stderr[-6000:], flush=True)
    return name, ok, seconds


if __name__ == "__main__":
    known = json.loads(TIMES.read_text()) if TIMES.exists() else {}
    names = [n for n in classes() if not sys.argv[1:] or any(a in n for a in sys.argv[1:])]
    if not names: sys.exit("No such tests")
    names.sort(key=lambda n: -known.get(n, 1e9))
    start = time.perf_counter()
    with ThreadPoolExecutor(JOBS) as pool:
        results = list(pool.map(run, names, [HELPERS + 2 * (i < FIRST) for i in range(len(names))]))
    TIMES.parent.mkdir(exist_ok=True)
    TIMES.write_text(json.dumps(known | {n: round(s, 1) for n, _, s in results}, indent=1))
    failed = [n for n, ok, _ in results if not ok]
    print(f"{len(results)} classes in {time.perf_counter() - start:.0f}s, " + (f"FAILED: {', '.join(failed)}" if failed else "all passed"))
    sys.exit(bool(failed))
