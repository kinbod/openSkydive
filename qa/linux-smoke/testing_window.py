"""Opens the AI Web testing window of the built app on an isolated X server.

  xvfb-run -a -s "-screen 0 1920x1080x24" dbus-run-session -- sh -c \
      'openbox & sleep 2; bridge/.venv/bin/python qa/linux-smoke/testing_window.py \
          --app src-tauri/target/debug/openskydive --out "$RUNNER_TEMP/testing-window"'

The window is the one the tray menu's Testing item opens. A trial has no tray to click and no webview to ask, so it
names the window on the command line (--open-testing). No model, no key and no browser: what is proven is that the
built app opens the workspace at a usable size and paints its page, which is what a broken bundle or a bad window
label breaks.

Exits 0 when every check passes, 1 when one fails. The app's output is left in --out for the CI artifact.
"""

import argparse
import os
import sys
import tempfile
from pathlib import Path

from PIL import ImageGrab

sys.path.append(str(Path(__file__).parent))
from smoke import ring, wait_for  # noqa: E402

from isolated_x11 import require_test_display  # noqa: E402
from second_start import Desk, STARTS_S, new_home  # noqa: E402

# The window's own words, in the two languages the app ships its menus in.
WORDS = ("testing", "测试")
# src-tauri/src/app.rs: the testing window's min_inner_size, below which it is some other window.
SMALLEST = (860, 600)


def workspace(x: "ring.X") -> dict | None:
    """The testing window, once it is on screen and too big to be a notice."""
    for window in ring.read(x, False):
        name = (window["title"] or "").lower()
        width, height = window["width"], window["height"]
        if window["viewable"] and name.startswith("openskydive") and any(word in name for word in WORDS):
            if width >= SMALLEST[0] and height >= SMALLEST[1]:
                return window
    return None


def painted(window: dict) -> bool:
    """Whether the webview drew a page: a window that never painted is one colour all over."""
    left, top = window["rx"], window["ry"]
    image = ImageGrab.grab((left, top, left + window["width"], top + window["height"]), xdisplay="").convert("RGB")
    colours = image.getcolors(maxcolors=64)
    return colours is None or len(colours) > 1


def check(desk: Desk) -> list[tuple[bool, str]]:
    desk.start(new_home())
    window = wait_for(lambda: workspace(desk.x), STARTS_S)
    if window is None:
        return [(False, f"the testing window did not open within {STARTS_S}s")]
    return [
        (True, f"the testing window opened as {window['title']!r} at {window['width']}x{window['height']}"),
        (painted(window), "the workspace painted its page"),
    ]


def main() -> int:
    require_test_display()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--app", required=True, help="the built app binary")
    ap.add_argument("--out", default=tempfile.mkdtemp(prefix="testing-window-"), help="where the app's output goes")
    a = ap.parse_args()
    out = Path(a.out)
    os.makedirs(out, exist_ok=True)
    desk = Desk([a.app, "--open-testing"], out, ring.X())
    try:
        results = check(desk)
    finally:
        logs = "".join(log.read_text(errors="replace") for log in out.glob("start-*.log"))
        desk.kill()
    results.append(("panicked" not in logs, "no Rust panic in the app's output"))
    for ok, line in results:
        print(("PASS  " if ok else "FAIL  ") + line)
    print(f"app output: {out}")
    return 0 if all(ok for ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
