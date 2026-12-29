# /// script
# requires-python = ">=3.12"
# dependencies = ["playwright"]
# ///
"""Films the testing window from the built app, into assets/testing/.

The pictures are the real view, not a mock: the script serves `dist/`, imports the sample cases and a
report from a real run through the window's own file inputs, and photographs what it renders. So the
fixture and the output stay honest -- if the view changes, the pictures change with it.

    uv run scripts/demo-testing/capture.py            # needs `playwright install chromium`, or Edge
"""

import argparse
import http.server
import socketserver
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DIST = ROOT / "dist"
OUT = ROOT / "assets" / "testing"
CASES = HERE / "cases.yaml"
REPORT = HERE / "report.json"
SIZE = {"width": 1500, "height": 1000}


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve(folder: Path):
    """A static server for the built frontend, on a port only this machine can reach."""

    class Handler(Quiet):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(folder), **kwargs)

    server = socketserver.TCPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def open_page(browser):
    """The testing view, in a browser the machine actually has."""
    for name in ("chromium", "msedge", "chrome"):
        try:
            context = browser.new_context(viewport=SIZE)
        except Exception:
            continue
        return context, context.new_page()
    raise SystemExit("no chromium, msedge or chrome: run `playwright install chromium` first")


def launch(playwright):
    """A browser this machine has: the downloaded chromium, else the Edge or Chrome it already runs."""
    for kwargs in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
        try:
            return playwright.chromium.launch(**kwargs)
        except Exception:
            continue
    raise SystemExit("no browser found: run `playwright install chromium`, or install Edge or Chrome")


def shoot(page, url: str) -> list[str]:
    page.goto(url + "/index.html?view=testing", wait_until="networkidle")
    page.evaluate("() => localStorage.clear()")
    page.reload(wait_until="networkidle")
    # The window's own import path, so the pictures show what a person would get from the same files.
    page.set_input_files("input.testing-import", str(CASES))
    page.wait_for_timeout(400)
    page.click('.testing-case-list button:has-text("开局、移动、重开")')
    page.wait_for_timeout(300)
    names = ["case-editor.png"]
    page.locator(".testing-editor").screenshot(path=str(OUT / names[0]))

    page.set_input_files('.testing-session input[accept*="json"]', str(REPORT))
    page.wait_for_timeout(600)
    page.evaluate("() => document.querySelectorAll('.testing-report details').forEach(d => { d.open = true; })")
    page.wait_for_timeout(200)
    for selector, name in ((".testing-report", "report.png"), (".testing-session-host", "session.png")):
        page.locator(selector).screenshot(path=str(OUT / name))
        names.append(name)
    page.screenshot(path=str(OUT / "window.png"), full_page=True)
    names.append("window.png")
    return names


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", default=str(DIST), help="the built frontend to serve")
    args = parser.parse_args()
    folder = Path(args.dist)
    if not (folder / "index.html").is_file():
        print(f"{folder} has no index.html: run `npm run build` first")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    server, url = serve(folder)
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = launch(playwright)
            context, page = open_page(browser)
            names = shoot(page, url)
            context.close()
            browser.close()
    finally:
        server.shutdown()
    for name in names:
        print(f"wrote {OUT / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
