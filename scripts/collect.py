"""Usage: collect.py [folder]   Saves every Path of Building code you copy, until you press Ctrl+C. Default folder: builds/top

On poe.ninja, filter the builds like yours, open a few characters and press the button that copies their Path of Building
code; each lands here as a file for scripts/compare.py. Only PoE2 build codes are kept: anything else you copy is ignored
and never stored. Nothing is sent or downloaded."""
import hashlib, re, sys, time, tkinter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.compare import decode


def save(xml, folder):
    """The new file, or None if this build is already there."""
    get = lambda k: (re.search(rb'<Build [^>]*\b' + k + rb'="([^"]*)"', xml) or [b"", b"unknown"])[1].decode("utf-8", "replace")
    kind = get(b"ascendClassName") if get(b"ascendClassName") not in ("None", "unknown") else get(b"className")
    name = re.sub(r"[^\w-]+", "-", f"{kind}-{get(b'level')}") + "-" + hashlib.sha256(xml).hexdigest()[:6]
    path = Path(folder) / f"{name}.xml"
    if path.exists(): return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(xml)
    return path


if __name__ == "__main__":
    if sys.argv[1:2] in (["-h"], ["--help"]): sys.exit(__doc__)
    folder, last, count = Path(sys.argv[1] if sys.argv[1:] else "builds/top"), None, 0
    window = tkinter.Tk(); window.withdraw()
    print(f"Copy Path of Building codes now; each is saved in {folder}. Ctrl+C when done.", flush=True)
    try:
        while True:
            try: text = window.clipboard_get()
            except tkinter.TclError: text = None  # empty, a picture, or in use by another program
            if text and text != last:
                last = text
                for xml in decode(text):
                    path = save(xml, folder)
                    count += path is not None
                    print(f"  {count}: {path.name}" if path else "  already saved", flush=True)
            window.update(); time.sleep(0.4)
    except KeyboardInterrupt:
        print(f"{count} saved. Next: scripts/compare.py yourbuild.xml {folder}")
