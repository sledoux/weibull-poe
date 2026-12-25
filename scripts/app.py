"""Usage: app.py [--port N] [--no-browser]   Opens Weibull as a page in your browser. It runs only on this computer."""
import argparse, sys, webbrowser
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.server import Server

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--port", type=int, default=8420); ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args()
    address = f"http://127.0.0.1:{args.port}/"
    try:
        server = Server(ROOT / "builds", args.port)
    except OSError:  # most likely a copy that is already open
        print(f"Port {args.port} is in use: Weibull may already be open at {address}\nIf it is not, start it with --port and another number.")
        if not args.no_browser: webbrowser.open(address)
        sys.exit(1)
    print(f"Weibull is open at {address}\nKeep this window open while you use it; close it to stop.", flush=True)
    if not args.no_browser: webbrowser.open(address)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.job.stop()
