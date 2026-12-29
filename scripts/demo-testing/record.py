"""Records the browser a testing session drives, into a GIF for the README.

Nothing here sends input: the session's own process clicks and types, while this watches the window and
asks the driver for a picture of it -- the same read the app uses for its own evidence. A window picture,
rather than a screen grab, so the clip holds the page and nothing else: no desktop, no other window that
happened to be on top, no display scaling to get wrong.

Run it with the bridge's own Python, which has both Pillow and the driver:

    bridge/.venv/Scripts/python.exe scripts/demo-testing/record.py --queue /tmp/demo
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT / "bridge"
HERE = Path(__file__).resolve().parent
OUT = ROOT / "assets" / "demo"
BRIDGE_PY = BRIDGE / (".venv/Scripts/python.exe" if os.name == "nt" else ".venv/bin/python")

GIF_WIDTH = 560
EVERY_S = 0.5
KEEP_EVERY = 3
FRAME_MS = 250
MAX_FRAMES = 120


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=HERE / "cases.yaml")
    parser.add_argument("--request", type=Path, default=None, help="a session request; built from --cases when absent")
    parser.add_argument("--queue", required=True, type=Path)
    parser.add_argument("--title", default="2048 Game", help="the page the session opens, matched in its title")
    parser.add_argument("--any-window", action="store_true",
                        help="keep the browser's first window when none matches --title, for a run that wanders")
    parser.add_argument("--out", type=Path, default=OUT / "real-web-testing.gif")
    args = parser.parse_args()

    request = args.request
    if request is None:
        # Only the deterministic case: a clip should not need a model, a key or a paid call.
        first = args.cases.read_text(encoding="utf-8").split("  - version: 1")[1]
        request = Path(tempfile.gettempdir()) / f"osd-demo-request-{args.out.stem}.json"
        request.write_text(json.dumps({
            "name": "web testing demo",
            "casesYaml": "cases:\n  - version: 1" + first,
            "session": {
                "mode": "cases",
                "baseUrl": "https://2048game.com",
                "browser": "chrome",
                "profile": "fresh",
                "allowedOrigins": "https://2048game.com",
            },
        }, ensure_ascii=False), encoding="utf-8")

    frames = args.out.parent / f".frames-{args.out.stem}"
    frames.mkdir(parents=True, exist_ok=True)
    for old in frames.glob("*.png"):
        old.unlink()

    done = threading.Event()
    taken = [0]
    looks = [0]
    blank = [0]

    def record():
        from computer_use import Computer

        with Computer() as computer:
            while not done.is_set():
                time.sleep(EVERY_S)
                looks[0] += 1
                if taken[0] >= MAX_FRAMES:
                    return
                if looks[0] % KEEP_EVERY:
                    continue
                try:
                    apps = list(computer.list_apps())
                except Exception:
                    continue
                browser = next((a for a in apps if "chrome" in str(getattr(a, "display_name", a)).lower()), None)
                if browser is None:
                    continue
                try:
                    rows = list(computer.list_windows(app_name=str(browser.display_name)).windows)
                except Exception:
                    continue
                # An exploratory run wanders to other pages, whose titles change: the window under test is
                # the browser's own, so fall back to it rather than losing the clip at the first click.
                page = next((r for r in rows if args.title in str(getattr(r, "title", ""))), None)
                if page is None and rows and args.any_window:
                    page = rows[0]
                if page is None:
                    continue
                try:
                    picture = computer.app(browser.id).read(view="image", window=page.window_ref)
                except Exception:
                    continue
                raw = getattr(picture, "screenshot", b"") or b""
                if len(raw) < 1000:
                    continue
                # A window that has not painted yet, or a page that rendered nothing, makes a white frame:
                # it fills the clip without showing anything, so it is not kept.
                import io

                from PIL import Image

                grey = Image.open(io.BytesIO(raw)).convert("L")
                low, high = grey.getextrema()
                if high - low < 12:
                    blank[0] += 1
                    continue
                frames.joinpath(f"{taken[0]:04d}.png").write_bytes(raw)
                taken[0] += 1

    worker = threading.Thread(target=record, daemon=True)
    worker.start()
    # The session's own stream is a protocol, not commentary: keep it in a file so the recording run stays readable.
    log = args.queue / "session.jsonl"
    args.queue.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as sink:
        run = subprocess.run(
            [str(BRIDGE_PY), "-m", "openskydive_bridge.testing", "run",
             "--request", str(request), "--queue", str(args.queue)],
            cwd=BRIDGE, stdout=sink, stderr=subprocess.STDOUT,
        )
    done.set()
    worker.join(timeout=10)
    print(f"session exit: {run.returncode} | frames: {taken[0]} kept of {looks[0]} looks, {blank[0]} blank skipped | session log: {log}")
    if taken[0] < 4:
        print("too few frames to show anything")
        return 1

    from PIL import Image

    # The driver frames every picture it hands a model with pixel rulers (visual/rulers.py, MARGINS). They
    # belong in what the model sees; a README clip is for people, so the frame is cut back to the content.
    try:
        from computer_use.visual.rulers import MARGINS as RIGHT_BOTTOM
    except Exception:
        RIGHT_BOTTOM = (64, 38)

    images = []
    for path in sorted(frames.glob("*.png")):
        picture = Image.open(path).convert("RGB")
        width = max(1, picture.width - RIGHT_BOTTOM[0])
        height = max(1, picture.height - RIGHT_BOTTOM[1])
        picture = picture.crop((0, 0, width, height))
        out_height = max(1, round(picture.height * GIF_WIDTH / picture.width))
        images.append(picture.resize((GIF_WIDTH, out_height)))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(args.out, save_all=True, append_images=images[1:], duration=FRAME_MS, loop=0, optimize=True)
    for old in frames.glob("*.png"):
        old.unlink()
    frames.rmdir()  # the pictures are in the GIF now; the folder is not part of the repository
    print(f"wrote {args.out} ({args.out.stat().st_size // 1024} KB, {len(images)} frames)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
