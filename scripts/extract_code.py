"""Usage: extract_code.py text.txt build.xml   Turns the Path of Building code in a text file into a build file."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.compare import decode

if len(sys.argv) != 3: sys.exit(__doc__)
found = decode(Path(sys.argv[1]).read_bytes().decode("utf-8", "replace"))
if not found: sys.exit("No Path of Building (PoE2) code in " + sys.argv[1])
build = max(found, key=len)
Path(sys.argv[2]).write_bytes(build)
print(f"ok: {len(build)} bytes" + (f", the largest of {len(found)} builds in the file" if len(found) > 1 else ""))
