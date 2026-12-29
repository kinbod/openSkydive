"""Real browser GUI adapter backed by openJiuwen's computer-use ``Computer`` SDK.

A dedicated Chrome/Edge window is launched with a test profile. Clicks, typing, keys and scrolling go
through the real desktop driver (``Computer``). The accessibility tree is used to resolve text/role
locators; an optional read-only Chrome DevTools connection resolves CSS selectors and collects console
and network errors. Screenshots come from the driver's window image.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence
from urllib.parse import quote, urlsplit, urlunsplit

from .browser import ElementMatch, Observation, PageState
from . import page_recorder

# How long a read that returns a whole page's worth of records may take. A routine CDP read is bounded far
# tighter; on an ad-heavy page the events that arrive while waiting crowd the answer out of a short window.
READ_BACK_S = 5.0

# --- accessibility tree parsing -------------------------------------------------------------------------

_ROLE_ALIASES = {
    "button": "button", "按钮": "button", "push button": "button", "toggle button": "button", "切换按钮": "button",
    "link": "link", "链接": "link",
    "textbox": "textbox", "text-input": "textbox", "text input": "textbox", "text field": "textbox",
    "textfield": "textbox", "search field": "searchbox", "searchbox": "searchbox", "搜索框": "searchbox",
    "文本输入框": "textbox", "安全文本输入框": "textbox", "密码框": "textbox",
    "checkbox": "checkbox", "check box": "checkbox", "复选框": "checkbox",
    "radio button": "radio", "radio": "radio", "单选按钮": "radio",
    "combobox": "combobox", "combo box": "combobox", "pop-up button": "combobox", "popup button": "combobox",
    "pop up button": "combobox", "组合框": "combobox", "下拉框": "combobox",
    "heading": "heading", "标题": "heading",
    "image": "image", "图片": "image", "图像": "image",
    "text": "text", "静态文本": "text", "文本": "text",
    "list": "list", "列表": "list", "listitem": "listitem", "列表项": "listitem", "row": "row", "行": "row",
    "cell": "cell", "单元格": "cell", "table": "table", "表格": "table",
    "menu": "menu", "menu bar": "menubar", "菜单栏": "menubar", "menu bar item": "menuitem", "菜单项": "menuitem",
    "menuitem": "menuitem", "tab": "tab", "选项卡": "tab", "tab group": "tablist", "选项卡组": "tablist",
    "toolbar": "toolbar", "工具栏": "toolbar", "scroll bar": "scrollbar", "滚动条": "scrollbar",
    "slider": "slider", "switch": "switch", "dialog": "dialog", "对话框": "dialog",
    "window": "window", "standard window": "window", "窗口": "window",
    "region": "region", "area": "region", "container": "container", "group": "group", "form": "form",
    "navigation": "navigation", "document": "document", "article": "article", "status": "status",
    "progress bar": "progressbar", "progress indicator": "progressbar", "spin button": "spinbutton",
    "separator": "separator", "tree": "tree", "treeitem": "treeitem", "grid": "grid",
    "close button": "button", "zoom button": "button", "minimize button": "button", "full screen button": "button",
}
_CANONICAL_ROLES = frozenset(set(_ROLE_ALIASES.values()))
_MULTIWORD_ROLES = (
    "standard window", "text field", "search field", "toggle button", "menu bar item", "radio button",
    "check box", "pop-up button", "close button", "zoom button", "minimize button", "full screen button",
    "scroll bar", "menu bar", "tab group", "list item", "progress indicator", "progress bar", "spin button",
)
_ACTIONABLE = ("button", "link", "textbox", "searchbox", "checkbox", "radio", "combobox", "menuitem", "tab", "switch")


@dataclass(frozen=True)
class TreeElement:
    number: int
    role: str
    raw_role: str
    label: str
    value: str
    url: str
    states: tuple[str, ...]
    line: str


def _canonical_role(raw_role: str, states: Iterable[str]) -> str:
    lowered = " ".join(raw_role.strip().lower().split())
    if lowered in _ROLE_ALIASES:
        return _ROLE_ALIASES[lowered]
    for state in states:
        token = state.strip().lower()
        if token in _ROLE_ALIASES:
            return _ROLE_ALIASES[token]
        if token in _CANONICAL_ROLES:
            return token
    for word, canonical in _ROLE_ALIASES.items():
        if lowered.startswith(word + " "):
            return canonical
    return lowered


def _split_segments(line: str) -> list[str]:
    return [part.strip(" |") for part in re.split(r"\s+\|\s+(?=(?:Region:\s*)?\d+\s)", line) if part.strip(" |")]


def _parse_segment(segment: str) -> TreeElement | None:
    match = re.match(r"^(?:Region:\s*)?(\d+)\s+(.*)$", segment)
    if match is None:
        return None
    number = int(match.group(1))
    rest = match.group(2).strip()
    paren = re.search(r"\(([^()]*)\)", rest)
    states: tuple[str, ...] = ()
    if paren is not None:
        before = rest[: paren.start()].strip()
        states = tuple(part.strip() for part in paren.group(1).split(",") if part.strip())
        after = rest[paren.end():].strip()
    else:
        lowered = rest.lower()
        prefix = next((role for role in _MULTIWORD_ROLES if lowered.startswith(role + " ")), None)
        if prefix is not None:
            before, after = rest[: len(prefix)].strip(), rest[len(prefix):].strip()
        else:
            parts = rest.split(None, 1)
            before = parts[0] if parts else ""
            after = parts[1] if len(parts) > 1 else ""
    role = _canonical_role(before, states)
    label_part = re.split(r",\s*(?:Value|URL|Document|Actions|Protected|Secondary Actions|Help|Activate|Labels for):", after, maxsplit=1)[0].strip()
    value = ""
    value_match = re.search(r'(?:^|,\s*)Value:\s*("(?:[^"\\]|\\.)*"|[^,|]*)', after)
    if value_match is not None:
        raw_value = value_match.group(1).strip()
        if raw_value.startswith('"') and raw_value.endswith('"'):
            try:
                value = json.loads(raw_value)
            except ValueError:
                value = raw_value[1:-1]
        else:
            value = raw_value
    url = ""
    url_match = re.search(r"(?:Document|URL):\s*(\S+)", after)
    if url_match is not None:
        url = url_match.group(1).rstrip(",")
    return TreeElement(number=number, role=role, raw_role=before, label=label_part, value=value, url=url,
                       states=states, line=segment)


def parse_tree(text: str) -> list[TreeElement]:
    """Parse the driver's accessibility tree text into elements, keeping the first occurrence of each number."""

    elements: list[TreeElement] = []
    seen: set[int] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or not (line[0].isdigit() or line.startswith("Region:")):
            continue
        # A line may hold several elements separated by ` | ` (common on macOS).
        for segment in _split_segments(line):
            element = _parse_segment(segment)
            if element is None or element.number in seen:
                continue
            seen.add(element.number)
            elements.append(element)
    return elements


def _tree_title(text: str) -> tuple[str, str]:
    url = ""
    title = ""
    for line in text.splitlines():
        url_match = re.search(r"Document:\s*(\S+)", line)
        if url_match and not url:
            url = url_match.group(1).rstrip(",")
        if not title and ("standard window" in line.lower() or line.strip().startswith("Window 0:")):
            window_match = re.search(r'Window \d+:\s*"([^"]*)"', line)
            if window_match:
                title = window_match.group(1)
            else:
                text_match = re.search(r"standard window\s+(.*?)(?:,\s*(?:Document|Actions|Value):|$)", line)
                if text_match:
                    title = text_match.group(1).strip()
        if title and url:
            break
    return title, url


def _image_size(data: bytes) -> tuple[int, int]:
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data.startswith(b"\xff\xd8"):
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                height = int.from_bytes(data[index + 5:index + 7], "big")
                width = int.from_bytes(data[index + 7:index + 9], "big")
                return width, height
            length = int.from_bytes(data[index + 2:index + 4], "big")
            if length <= 2:
                break
            index += 2 + length
    return 0, 0


# --- optional read-only CDP observer -------------------------------------------------------------------

def pick_target(pages: list[dict[str, Any]], wanted: str | None = None) -> dict[str, Any] | None:
    """The page this channel should read: the tab it attached to before, else the first real page.

    Without the pin, a site that opens another tab (an ad, a link the agent followed) leaves a reconnect
    reading that tab instead: the recorder then reports an empty page while the window under test kept
    receiving every action.
    """
    if wanted is not None:
        for item in pages:
            if item.get("id") == wanted:
                return item
    usable = [item for item in pages if item.get("type") == "page"]
    preferred = [
        item for item in usable
        if not str(item.get("url") or "").startswith(("chrome://", "devtools://")) and item.get("url") not in ("about:blank", "")
    ]
    return (preferred or usable or pages or [None])[0]


class BrowserCdp:
    """Read-only CDP helper for CSS selector bounds, current URL and console/network errors.

    Importing and connecting are optional: when ``websockets`` is unavailable or Chrome's debugging port
    cannot be reached, the browser adapter still works with the accessibility tree and reports no CDP events.
    """

    def __init__(self, port: int, *, timeout: float = 1.5):
        self.port = port
        self.timeout = timeout
        self._ws: Any = None
        self._next_id = 0
        self._console: list[str] = []
        self._network: list[str] = []
        self._pending_events: list[dict[str, Any]] = []
        self._recorder_hook = False
        self._target: str | None = None

    def record_in_new_documents(self, source: str) -> bool:
        """Run this script at the start of every document this tab loads, not only the one open now.

        A page that reloads or navigates mid-step takes its listeners and its window with it, and every
        action after that is unseen: against a real site the recorder caught a click made before the
        reload and nothing after it.
        """
        if self._recorder_hook:
            return True
        try:
            self._send("Page.enable", {})
            self._send("Page.addScriptToEvaluateOnNewDocument", {"source": source})
        except Exception:
            return False
        self._recorder_hook = True
        return True

    def _http_json(self, path: str) -> Any:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=self.timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def connect(self) -> bool:
        if self._ws is not None:
            return True
        try:
            from websockets.sync.client import connect
        except Exception:
            return False
        try:
            target = pick_target(self._http_json("/json"), self._target)
            if target is None:
                return False
            self._target = target.get("id") or self._target
            ws = connect(target["webSocketDebuggerUrl"], open_timeout=self.timeout, close_timeout=0.2, max_size=16 * 1024 * 1024)
            self._ws = ws
            for method in ("Runtime.enable", "Log.enable", "Network.enable"):
                self._send(method, {})
            self.drain()
            return True
        except Exception:
            self._ws = None
            return False

    def _send(self, method: str, params: dict[str, Any], timeout: float | None = None) -> Any:
        # A channel that died between two calls is normal: the page navigated, or a step ran for a minute
        # while the agent worked and the socket closed on the way. Ask once more after reconnecting, instead
        # of answering "the page said nothing" -- which is what made a real run report no actions while the
        # page still held all nine of them, unemptied because the read never arrived.
        for attempt in (0, 1):
            if self._ws is None and not self.connect():
                return None
            try:
                return self._request(method, params, timeout)
            except Exception:
                self._ws = None
                # A new connection is a fresh session with Chrome: whatever script was registered to run in
                # every new document belongs to the one that just died.
                self._recorder_hook = False
                if attempt:
                    return None
        return None

    def _request(self, method: str, params: dict[str, Any], timeout: float | None) -> Any:
        self._next_id += 1
        request_id = self._next_id
        self._ws.send(json.dumps({"id": request_id, "method": method, "params": params}))
        # The wait is bounded by the clock, not by how many events arrive first: a page full of ad
        # requests answers a plain read late, and a short bound reads as "the page said nothing".
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while time.monotonic() < deadline:
            try:
                message = json.loads(self._ws.recv(timeout=max(0.01, deadline - time.monotonic())))
            except TimeoutError:
                break
            if message.get("id") == request_id:
                return message.get("result")
            self._event(message)
        return None

    def _event(self, message: Mapping[str, Any]) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "Runtime.exceptionThrown":
            details = params.get("exceptionDetails") or {}
            text = details.get("text") or (details.get("exception") or {}).get("description") or "Uncaught exception"
            self._console.append(str(text)[:500])
        elif method == "Runtime.consoleAPICalled" and params.get("type") == "error":
            args = params.get("args") or []
            self._console.append(" ".join(str(arg.get("value") or arg.get("description") or "") for arg in args)[:500] or "console.error")
        elif method == "Log.entryAdded":
            entry = params.get("entry") or {}
            if entry.get("level") == "error":
                self._console.append(str(entry.get("text") or "log error")[:500])
        elif method == "Network.loadingFailed" and not params.get("canceled"):
            self._network.append(f"{params.get('errorText') or 'request failed'} ({params.get('type') or 'request'})"[:500])
        elif method == "Network.responseReceived":
            response = params.get("response") or {}
            if int(response.get("status") or 0) >= 500:
                self._network.append(f"HTTP {response.get('status')} {response.get('url') or ''}"[:500])
        elif method == "Page.frameNavigated":
            frame = params.get("frame") or {}
            if not frame.get("parentId"):
                self._frame_url = frame.get("url") or ""

    def drain(self) -> None:
        if self._ws is None:
            return
        try:
            while True:
                message = json.loads(self._ws.recv(timeout=0.01))
                self._event(message)
        except Exception:
            pass

    def evaluate(self, expression: str, timeout: float | None = None) -> Any:
        result = self._send("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True}, timeout=timeout)
        if not isinstance(result, dict):
            return None
        if result.get("exceptionDetails"):
            return None
        return (result.get("result") or {}).get("value")

    def _center_of(self, expression: str, arg: Any) -> dict[str, Any] | None:
        value = self.evaluate(f"({expression})({json.dumps(arg)})")
        return value if isinstance(value, dict) else None

    _PATH_OF = (
        "const pathOf = e => { const parts = []; while (e && e.nodeType === 1 && e !== document.documentElement) { "
        "let i = 0, s = e; while ((s = s.previousElementSibling)) i++; "
        "parts.unshift(e.tagName.toLowerCase() + ':nth-child(' + (i + 1) + ')'); e = e.parentElement; } "
        "return parts.length ? 'html > ' + parts.join(' > ') : 'body'; }; "
    )

    def selector_target(self, selector: str) -> dict[str, Any] | None:
        expression = (
            "sel => { let e; try { e = document.querySelector(sel); } catch (_) { return null; } "
            "if (!e) return null; const r = e.getBoundingClientRect(); "
            + self._PATH_OF
            + page_recorder.DESCRIBE
            + "return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: window.innerWidth, h: window.innerHeight, "
            "innerW: window.innerWidth, innerH: window.innerHeight, selector: sel, recSelector: describe(e), "
            "url: location.href, title: document.title, "
            "text: (e.innerText || e.value || e.getAttribute('aria-label') || '').slice(0, 120)}; }"
        )
        return self._center_of(expression, selector)

    def text_target(self, text: str, exact: bool, nth: int) -> dict[str, Any] | None:
        expression = (
            "arg => { const needle = arg.text.trim().toLowerCase(); "
            "const nodes = [...document.querySelectorAll('button,a,input,textarea,select,label,[role],h1,h2,h3,h4,h5,h6,p,span,div,li')]; "
            "const labelOf = e => (e.getAttribute('aria-label') || e.getAttribute('placeholder') || (e.labels && e.labels[0] && e.labels[0].innerText) || e.value || e.innerText || '').trim(); "
            "const matches = nodes.filter(e => { const r = e.getBoundingClientRect(); if (r.width <= 0 || r.height <= 0) return false; "
            "const label = labelOf(e).toLowerCase(); return arg.exact ? label === needle : label.includes(needle); }); "
            "matches.sort((a,b) => { const act = e => /^(BUTTON|A|INPUT|TEXTAREA|SELECT)$/.test(e.tagName) || e.getAttribute('role') ? 0 : 1; return act(a)-act(b); }); "
            "const e = matches[arg.nth]; if (!e) return null; const r = e.getBoundingClientRect(); "
            + self._PATH_OF
            + page_recorder.DESCRIBE
            + "return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: window.innerWidth, h: window.innerHeight, "
            "innerW: window.innerWidth, innerH: window.innerHeight, selector: pathOf(e), recSelector: describe(e), url: location.href, title: document.title, text: labelOf(e).slice(0,120)}; }"
        )
        return self._center_of(expression, {"text": text, "exact": exact, "nth": nth})

    def role_target(self, role: str, name: str | None, nth: int) -> dict[str, Any] | None:
        expression = (
            "arg => { const roles = /*__ROLES__*/; const selectors = roles[arg.role] || ('[role=\"' + arg.role + '\"]'); "
            "const nodes = [...document.querySelectorAll(selectors)]; const needle = (arg.name || '').trim().toLowerCase(); "
            "const nameOf = e => (e.getAttribute('aria-label') || (e.labels && e.labels[0] && e.labels[0].innerText) || e.value || e.innerText || e.getAttribute('title') || '').trim(); "
            "const matches = nodes.filter(e => { const r = e.getBoundingClientRect(); if (r.width <= 0 || r.height <= 0) return false; "
            "return !needle || nameOf(e).toLowerCase().includes(needle); }); "
            "const e = matches[arg.nth]; if (!e) return null; const r = e.getBoundingClientRect(); "
            + self._PATH_OF
            + page_recorder.DESCRIBE
            + "return {x: r.left + r.width / 2, y: r.top + r.height / 2, w: window.innerWidth, h: window.innerHeight, "
            "innerW: window.innerWidth, innerH: window.innerHeight, selector: pathOf(e), recSelector: describe(e), url: location.href, title: document.title, text: nameOf(e).slice(0,120)}; }"
        ).replace("/*__ROLES__*/", json.dumps({
            "button": "button,[role=button],input[type=button],input[type=submit]",
            "link": "a[href],[role=link]",
            "textbox": "input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]),textarea,[role=textbox],[contenteditable=true]",
            "checkbox": "input[type=checkbox],[role=checkbox]",
            "radio": "input[type=radio],[role=radio]",
            "combobox": "select,[role=combobox]",
            "heading": "h1,h2,h3,h4,h5,h6,[role=heading]",
            "image": "img,[role=img]",
            "list": "ul,ol,[role=list]",
            "listitem": "li,[role=listitem]",
            "tab": "[role=tab]",
            "menuitem": "[role=menuitem]",
            "switch": "input[type=checkbox][role=switch],[role=switch]",
        }))
        return self._center_of(expression, {"role": role, "name": name or "", "nth": nth})

    def navigate(self, url: str) -> str | None:
        """None when the browser took the address, Chrome's own reason when it refused, "" when it did not answer."""
        self._send("Page.enable", {})
        result = self._send("Page.navigate", {"url": url})
        if not isinstance(result, dict):
            return ""
        if result.get("errorText"):
            return str(result["errorText"])
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            time.sleep(0.2)
            current = self.evaluate("document.readyState === 'complete' ? location.href : ''")
            if isinstance(current, str) and current and not current.startswith("about:"):
                return None
        return None

    def set_file_input(self, selector: str, path: str) -> bool:
        document = self._send("DOM.getDocument", {})
        root = (document or {}).get("root") if isinstance(document, dict) else None
        if not isinstance(root, dict):
            return False
        node = self._send("DOM.querySelector", {"nodeId": root.get("nodeId"), "selector": selector})
        node_id = (node or {}).get("nodeId") if isinstance(node, dict) else None
        if not node_id:
            return False
        self._send("DOM.setFileInputFiles", {"nodeId": node_id, "files": [path]})
        return True

    def viewport(self) -> tuple[float, float, float] | None:
        """The page's CSS size and its device pixel ratio: what turns a point into the window image's pixels."""
        value = self.evaluate("({w: innerWidth, h: innerHeight, dpr: devicePixelRatio || 1})")
        if isinstance(value, dict) and value.get("w") and value.get("h"):
            return float(value["w"]), float(value["h"]), float(value.get("dpr") or 1)
        return None

    def point_target(self, x: float, y: float) -> str | None:
        """The recorder's selector for whatever the page has at a normalized point, or None without one."""
        expression = (
            "p => { const e = document.elementFromPoint(p[0] * innerWidth, p[1] * innerHeight); "
            "if (!e || e === document.documentElement || e === document.body) return null; "
            + page_recorder.DESCRIBE
            + "return describe(e); }"
        )
        value = self.evaluate(f"(({expression}))({json.dumps([x, y])})")
        return value if isinstance(value, str) and value else None

    def page_state(self) -> tuple[str, str]:
        value = self.evaluate("({url: location.href, title: document.title})")
        if isinstance(value, dict):
            return str(value.get("url") or ""), str(value.get("title") or "")
        return "", ""

    def take_errors(self) -> tuple[tuple[str, ...], tuple[str, ...]]:
        self.drain()
        console = list(dict.fromkeys(self._console))
        network = list(dict.fromkeys(self._network))
        self._console.clear()
        self._network.clear()
        return tuple(console), tuple(network)

    def close_browser(self) -> None:
        """Ask Chrome to close the whole browser process tree through its browser-level CDP socket."""
        try:
            from websockets.sync.client import connect

            with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/version", timeout=self.timeout) as response:
                info = json.loads(response.read().decode("utf-8"))
            browser_ws = info.get("webSocketDebuggerUrl")
            if not browser_ws:
                return
            with connect(browser_ws, open_timeout=self.timeout, close_timeout=0.2) as ws:
                ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
        except Exception:
            pass

    def close(self) -> None:
        ws, self._ws = self._ws, None
        if ws is not None:
            with contextlib.suppress(Exception):
                ws.close()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def find_browser_executable(browser: str, env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    override = (env.get("OPENSKYDIVE_TEST_BROWSER_PATH") or "").strip()
    if override:
        return Path(override)
    choice = browser.strip().lower()
    candidates: list[Path] = []
    if sys.platform == "win32":
        pf = env.get("PROGRAMFILES", r"C:\Program Files")
        pf86 = env.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")
        local = env.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))
        if choice in ("edge", "msedge"):
            candidates = [Path(pf86) / "Microsoft/Edge/Application/msedge.exe", Path(pf) / "Microsoft/Edge/Application/msedge.exe"]
        else:
            candidates = [Path(pf) / "Google/Chrome/Application/chrome.exe", Path(pf86) / "Google/Chrome/Application/chrome.exe", Path(local) / "Google/Chrome/Application/chrome.exe"]
    elif sys.platform == "darwin":
        if choice in ("edge", "msedge"):
            candidates = [Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
        else:
            candidates = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"), Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    else:
        names = ["microsoft-edge", "microsoft-edge-stable"] if choice in ("edge", "msedge") else ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]
        for name in names:
            found = shutil.which(name)
            if found:
                return Path(found)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"Could not find {browser} executable; set OPENSKYDIVE_TEST_BROWSER_PATH")


# --- adapter --------------------------------------------------------------------------------------------

class ComputerUseBrowser:
    """BrowserApp over the real openJiuwen computer-use ``Computer`` and a dedicated browser window."""

    def __init__(
        self,
        browser: str = "chrome",
        profile: str = "fresh",
        *,
        executable: Path | str | None = None,
        app_name: str | None = None,
        computer_factory: Callable[[], Any] | None = None,
        launcher: Callable[[Sequence[str]], subprocess.Popen] | None = None,
        cdp_factory: Callable[[int], BrowserCdp] | None = None,
        visual_locator: Callable[[str, bytes], tuple[float, float] | None] | None = None,
        fixtures: Mapping[str, Callable[[], None]] | None = None,
        width: int = 1280,
        height: int = 900,
        start_timeout: float = 30.0,
        channel_timeout: float = 10.0,
        profile_root: Path | None = None,
    ):
        self.browser = browser.strip().lower()
        self.profile_name = profile or "fresh"
        self.executable = Path(executable) if executable is not None else None
        if app_name is None:
            app_name = "Microsoft Edge" if self.browser in ("edge", "msedge") else "Google Chrome"
        self.app_name = app_name
        self._computer_factory = computer_factory
        self._custom_computer = computer_factory is not None
        self._launcher = launcher or (lambda command: subprocess.Popen(list(command), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        self._cdp_factory = cdp_factory or (lambda port: BrowserCdp(port))
        self._visual_locator = visual_locator
        self._fixtures = dict(fixtures or {})
        self.width, self.height = width, height
        self.start_timeout = start_timeout
        self.channel_timeout = channel_timeout
        self._profile_root = profile_root
        self._profile_dir: Path | None = None
        self._existing_apps: set[str] = set()
        self._process: Any = None
        self._computer: Any = None
        self._computer_ctx: Any = None
        self._app: Any = None
        self._cdp: BrowserCdp | None = None
        self._debug_port: int | None = None
        self._tree_text = ""
        self._elements: list[TreeElement] = []
        self._snapshot = 0
        self._url = ""
        self._title = ""
        self._size = (width, height)
        self._viewport_size: tuple[float, float] | None = None
        self._viewport_for: tuple[int, int] | None = None
        self._running = False

    # lifecycle
    @classmethod
    def launch(cls, **kwargs: Any) -> "ComputerUseBrowser":
        adapter = cls(**kwargs)
        adapter.start()
        return adapter

    @contextlib.contextmanager
    def _quiet(self):
        # The computer-use SDK prints what it reads to stdout; keep it out of the testing protocol's JSONL.
        with contextlib.redirect_stdout(io.StringIO()):
            yield

    def _visible_apps(self) -> list[Any]:
        try:
            with self._quiet():
                return list(self._computer.list_apps())
        except Exception:
            return []

    @staticmethod
    def _app_identity(app: Any) -> str:
        return str(getattr(app, "id", None) if getattr(app, "id", None) is not None else getattr(app, "display_name", ""))

    def start(self) -> None:
        if self._running:
            return
        if self.executable is None:
            self.executable = find_browser_executable(self.browser)
        if self.profile_name == "fresh":
            self._profile_dir = Path(tempfile.mkdtemp(prefix="openskydive-test-profile-"))
        else:
            root = self._profile_root or (Path.home() / ".openskydive" / "testing" / "profiles")
            self._profile_dir = root / re.sub(r"[^A-Za-z0-9._-]", "_", self.profile_name)
            self._profile_dir.mkdir(parents=True, exist_ok=True)
        if self._computer_factory is None:
            try:
                from computer_use import Computer
            except ModuleNotFoundError as error:  # pragma: no cover - depends on installed driver
                raise RuntimeError("computer-use is not installed in this Python environment") from error
            self._computer_factory = Computer
        self._computer_ctx = self._computer_factory()
        self._computer = self._computer_ctx.__enter__()
        self._existing_apps = {self._app_identity(app) for app in self._visible_apps()}
        self._debug_port = _free_port()
        start_page = "data:text/html;charset=utf-8," + quote("<title>openSkydive Test</title>")
        command = [
            str(self.executable),
            f"--user-data-dir={self._profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-features=Translate,TranslateUI,CalculateNativeWinOcclusion",
            "--lang=en-US",
            f"--window-size={self.width},{self.height}",
            "--window-position=40,40",
            f"--remote-debugging-port={self._debug_port}",
            f"--app={start_page}",
        ]
        self._process = self._launcher(command)
        try:
            self._app = self._wait_for_app()
            self._cdp = self._cdp_factory(self._debug_port)
            if self._cdp is not None and not self._wait_for_channel(self.channel_timeout):
                # Better to say so once, here, than to let every later call half work: with no channel the
                # adapter uses the accessibility tree and the address bar, which is a real path, not a failure.
                self._cdp = None
            self._refresh(include_screenshot=True)
            self._activate()
            self._running = True
        except Exception:
            self.close()
            raise

    @staticmethod
    def _front_window(user32: Any, title: str) -> int:
        """The browser's own window for this title, or 0 for none. A small helper window of Chrome's or Edge's
        resolves to the window behind it; anything the bridge cannot name falls back to the title match."""
        from ..foreground import browser_window

        found = user32.FindWindowW(None, title) if title else 0
        if not found:
            return 0
        return browser_window(user32, found) or found

    def _activate(self) -> None:
        """Bring our browser window to the foreground and make Chrome treat its page as visible."""
        if self._cdp is not None:
            with contextlib.suppress(Exception):
                self._cdp._send("Page.bringToFront", {})
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            elements = parse_tree(self._tree_text)
            title = elements[0].label if elements else ""
            user32 = ctypes.windll.user32
            hwnd = self._front_window(user32, title)
            if hwnd:
                if user32.IsIconic(hwnd):
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                hidden = False
                if self._cdp is not None:
                    with contextlib.suppress(Exception):
                        hidden = bool(self._cdp.evaluate("document.visibilityState === 'hidden'"))
                if hidden:
                    # Chrome can report the window as occluded despite being on screen; a minimize/restore makes the
                    # renderer paint and accept real keyboard/mouse focus again.
                    user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                    time.sleep(0.25)
                    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
                time.sleep(0.3)
                if self._cdp is not None:
                    with contextlib.suppress(Exception):
                        self._cdp._send("Page.bringToFront", {})
        except Exception:
            pass
        with contextlib.suppress(Exception):
            self._refresh(include_screenshot=False)

    def _wait_for_channel(self, limit: float = 10.0) -> bool:
        """Chrome binds its debugging port a moment after its window appears.

        Without this wait the first ask of the session -- usually the first ``goto`` -- reaches a port that
        is not listening yet, and an unanswered read looks exactly like a browser that refused the address.
        Later calls then succeed, which is why such a run fails at step one and works from step three on.
        """
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            try:
                if self._cdp.connect():
                    return True
            except Exception:
                pass
            time.sleep(0.3)
        return False

    def _wait_for_app(self) -> Any:
        deadline = time.monotonic() + self.start_timeout
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                apps = self._visible_apps()
                edge = self.browser in ("edge", "msedge")
                markers = ("msedge", "microsoft edge", "edge") if edge else ("chrome", "chromium")
                def is_ours(app: Any) -> bool:
                    names = [str(alias).lower() for alias in (getattr(app, "aliases", ()) or ())]
                    names.append(str(getattr(app, "display_name", "")).lower())
                    return any(marker in name for name in names for marker in markers)
                new_chrome = [
                    app for app in apps
                    if self._app_identity(app) not in self._existing_apps
                    and getattr(app, "visible_window_count", 1) > 0
                    and is_ours(app)
                ]
                target = new_chrome[-1] if new_chrome else None
                if target is not None:
                    selector = getattr(target, "id", None) if getattr(target, "id", None) is not None else getattr(target, "display_name", None)
                    with self._quiet():
                        app = self._computer.app(selector)
                        obs = app.read(view="tree")
                    if getattr(obs, "text", ""):
                        return app
                elif self._custom_computer:
                    with self._quiet():
                        app = self._computer.app(self.app_name)
                        obs = app.read(view="tree")
                    if getattr(obs, "text", ""):
                        return app
                # Never call computer.app(name) as a fallback for the real driver: for a closed app the driver opens
                # it, which would start a separate default-profile Chrome window we do not own.
            except Exception as error:  # the browser may not have opened its window yet
                last_error = error
            time.sleep(0.5)
        raise RuntimeError(f"browser window {self.app_name!r} did not appear: {last_error}")

    def close(self) -> None:
        self._running = False
        if self._cdp is not None:
            try:
                self._cdp.close_browser()
            except Exception:
                pass
            self._cdp.close()
            self._cdp = None
        if self._computer is not None and self._computer_ctx is not None:
            with self._quiet(), contextlib.suppress(Exception):
                self._computer_ctx.__exit__(None, None, None)
        self._computer = None
        self._computer_ctx = None
        self._app = None
        if self._process is not None:
            if sys.platform == "win32" and hasattr(self._process, "pid"):
                with contextlib.suppress(Exception):
                    subprocess.run(["taskkill", "/PID", str(self._process.pid), "/T", "/F"], capture_output=True, timeout=10)
            with contextlib.suppress(Exception):
                self._process.terminate()
            with contextlib.suppress(Exception):
                self._process.wait(timeout=5)
            self._process = None
        if self.profile_name == "fresh" and self._profile_dir is not None:
            with contextlib.suppress(Exception):
                shutil.rmtree(self._profile_dir, ignore_errors=True)

    def __enter__(self) -> "ComputerUseBrowser":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # page-action recorder for ai steps (see page_recorder.py)
    def start_recording(self) -> None:
        """Install the passive page listener; a later take_recorded_actions() returns what the page received.

        Drained first so a new step starts clean, and registered for the documents this tab has not loaded
        yet: a page that reloads mid-step would otherwise stop being watched from that moment on.
        """
        if self._cdp is None:
            return
        with contextlib.suppress(Exception):
            self._cdp.evaluate(page_recorder.TAKE)
            self._cdp.record_in_new_documents(page_recorder.INSTALL)
            self._cdp.evaluate(page_recorder.INSTALL)

    def take_recorded_actions(self) -> list[dict[str, Any]]:
        if self._cdp is None:
            return []
        try:
            # A step's worth of records is the largest answer this channel ever asks for, and it is asked
            # for on the page the agent just kept busy: give it longer than a routine read.
            return page_recorder.parse(self._cdp.evaluate(page_recorder.TAKE, timeout=READ_BACK_S))
        except Exception:
            return []

    def recording_state(self) -> dict[str, Any]:
        """Why a step recorded nothing, as the page itself says it.

        An empty list blames the agent; it is more often the channel. This is what the report shows when an
        ai step's actions come back empty, so the reason is read once, here, instead of guessed later.
        """
        if self._cdp is None:
            return {"cdp": False, "reason": "no read-only CDP connection to this browser"}
        try:
            stored = self._cdp.evaluate("sessionStorage.getItem('__openskydiveRecords')")
            return {
                "cdp": True,
                "page": str(self._cdp.evaluate("location.href") or "")[:160],
                "listener": self._cdp.evaluate("typeof window.__openskydiveRecorder") == "object",
                "live": self._cdp.evaluate("(window.__openskydiveRecorder || []).length") or 0,
                "stored": len(json.loads(stored)) if isinstance(stored, str) and stored else 0,
            }
        except Exception as error:  # the answer the person needs is why there is no answer
            return {"cdp": True, "reason": f"the page could not be asked: {type(error).__name__}"}

    def list_interactive_elements(self) -> list[dict[str, Any]]:
        """What a person could operate on the page right now, for a heal suggestion to choose from."""
        if self._cdp is None:
            return []
        try:
            return page_recorder.parse_elements(self._cdp.evaluate(page_recorder.LIST, timeout=READ_BACK_S))
        except Exception:
            return []

    # tree and state
    def _refresh(self, *, include_screenshot: bool = False) -> Observation:
        if self._app is None:
            raise RuntimeError("browser is not started")
        with self._quiet():
            # On Windows, foreground preparation lets real keyboard input reach this browser window.
            obs = self._app.read(view="tree", allow_foreground=(sys.platform == "win32"))
        self._tree_text = str(getattr(obs, "text", "") or "")
        self._elements = parse_tree(self._tree_text)
        self._snapshot += 1
        title, url = _tree_title(self._tree_text)
        cdp_url, cdp_title = ("", "")
        if self._cdp is not None:
            try:
                cdp_url, cdp_title = self._cdp.page_state()
            except Exception:
                cdp_url = cdp_title = ""
        if cdp_url:
            self._url = cdp_url
        elif url:
            self._url = url
        if cdp_title:
            self._title = cdp_title
        elif title:
            self._title = title
        screenshot = b""
        console: tuple[str, ...] = ()
        network: tuple[str, ...] = ()
        if include_screenshot:
            try:
                with self._quiet():
                    shot_obs = self._app.read(view="image", window=0)
                raw = getattr(shot_obs, "screenshot", b"") or b""
                screenshot = bytes(raw)
                width, height = _image_size(screenshot)
                if width > 0 and height > 0:
                    self._size = (width, height)
            except Exception:
                screenshot = b""
            if self._cdp is not None:
                try:
                    console, network = self._cdp.take_errors()
                except Exception:
                    pass
        return Observation(url=self._url, title=self._title, text=self._tree_text, screenshot=screenshot,
                           console_errors=console, network_errors=network)

    def page_text(self) -> str:
        """What the page shows, read from the document: innerText skips hidden nodes, as a person would."""
        if self._cdp is None:
            return ""
        try:
            value = self._cdp.evaluate("document.body ? document.body.innerText : ''")
        except Exception:
            return ""
        return value if isinstance(value, str) else ""

    def state(self) -> PageState:
        if self._app is not None:
            self._refresh(include_screenshot=False)
        return PageState(url=self._url, title=self._title)

    def observe(self) -> Observation:
        return self._refresh(include_screenshot=True)

    # locators
    def _match_element(self, element: TreeElement, kind: str) -> ElementMatch:
        return ElementMatch(point=(0.5, 0.5), description=element.label or element.raw_role,
                            element_id=f"n:{element.number}", matched_kind=kind)

    @staticmethod
    def _cdp_match(target: dict[str, Any], kind: str) -> ElementMatch:
        inner_w = float(target.get("innerW") or target.get("w") or 1)
        inner_h = float(target.get("innerH") or target.get("h") or 1)
        x = max(0.0, min(1.0, float(target.get("x") or 0) / inner_w))
        y = max(0.0, min(1.0, float(target.get("y") or 0) / inner_h))
        # The recorder's selector when the page computed one, else the locator's own; coverage matches on it.
        return ElementMatch(point=(x, y), description=str(target.get("text") or ""), rect=target, matched_kind=kind,
                            selector=str(target.get("recSelector") or target.get("selector") or "") or None)

    def find_text(self, text: str, *, exact: bool = False, nth: int = 0) -> ElementMatch | None:
        if self._cdp is not None:
            try:
                target = self._cdp.text_target(text, exact, nth)
            except Exception:
                target = None
            if target:
                if target.get("url"):
                    self._url = str(target["url"])
                if target.get("title"):
                    self._title = str(target["title"])
                return self._cdp_match(target, "text")
        self._refresh()
        needle = text.strip().casefold()
        def matches(element: TreeElement) -> bool:
            haystacks = (element.label.casefold(), element.value.casefold())
            return any((item == needle if exact else needle in item) for item in haystacks if item)
        found = [element for element in self._elements if matches(element)]
        found.sort(key=lambda element: (0 if element.role in _ACTIONABLE else 1, element.number))
        return self._match_element(found[nth], "text") if len(found) > nth else None

    def find_role(self, role: str, name: str | None = None, *, nth: int = 0) -> ElementMatch | None:
        canonical = _canonical_role(role, ())
        if self._cdp is not None:
            try:
                target = self._cdp.role_target(canonical, name, nth)
            except Exception:
                target = None
            if target:
                if target.get("url"):
                    self._url = str(target["url"])
                if target.get("title"):
                    self._title = str(target["title"])
                return self._cdp_match(target, "role")
        self._refresh()
        needle = (name or "").strip().casefold()
        found = [element for element in self._elements if element.role == canonical and (not needle or needle in element.label.casefold())]
        return self._match_element(found[nth], "role") if len(found) > nth else None

    def find_selector(self, selector: str, *, nth: int = 0) -> ElementMatch | None:
        if nth != 0:
            return None
        if self._cdp is None:
            return None
        try:
            target = self._cdp.selector_target(selector)
        except Exception:
            target = None
        if not target:
            return None
        if target.get("url"):
            self._url = str(target["url"])
        if target.get("title"):
            self._title = str(target["title"])
        target = {**target, "selector": selector}
        return self._cdp_match(target, "selector")

    def find_visual(self, description: str) -> ElementMatch | None:
        if self._visual_locator is None:
            # Saying "not found" would send a person to look at a page for a button nobody tried to find.
            raise RuntimeError("no visual locator is configured for this runner: a visual target needs the local locate model")
        observation = self.observe()
        found = self._visual_locator(description, observation.screenshot)
        if found is None:
            return None
        x, y = found
        return ElementMatch(point=(max(0.0, min(1.0, x)), max(0.0, min(1.0, y))), description=description, matched_kind="visual")

    def point(self, x: float, y: float) -> ElementMatch:
        match = ElementMatch(point=(x, y), description=f"point {x:.3f},{y:.3f}", matched_kind="point")
        # A click at a point still lands on a control, and coverage can only count what it can name: ask the page
        # what is there, the same way the element list describes it.
        if self._cdp is not None:
            try:
                named = self._cdp.point_target(x, y)
            except Exception:
                named = None
            if named:
                match = replace(match, selector=named)
        return match

    # actions
    def _address_key(self) -> str:
        return "cmd+l" if sys.platform == "darwin" else "ctrl+l"

    def goto(self, url: str) -> None:
        if self._cdp is not None:
            refused: str | None = None
            error: str | None = None
            for attempt in (0, 1):
                try:
                    refused = self._cdp.navigate(url)
                    error = None
                    break
                except Exception as given:
                    # The tab may still be starting when the first step asks it to go somewhere.
                    error = f"{type(given).__name__}: {given}"
                    time.sleep(0.5)
            if error is not None:
                # The channel was there and the ask failed. Typing the address instead blames the keyboard
                # for a channel problem -- and a driver that refuses unapproved shortcuts fails it again.
                raise RuntimeError(f"the browser could not be told to open {url}: {error}")
            if refused is None:
                self._url = url
                time.sleep(0.3)
                self._refresh()
                self._activate()
                return
            # Chrome said no. Typing the same address into the bar would fail the same way and report a
            # keyboard problem on the error page instead of the address that was refused.
            if refused:
                raise RuntimeError(f"the browser refused {url}: {refused}")
            raise RuntimeError(f"the browser gave no reason for not opening {url}")
        app = self._require_app()
        with self._quiet():
            app.press_key(self._address_key(), window=0)
            app.type_text(url, window=0)
            app.press_key("enter", window=0)
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            time.sleep(0.4)
            self._refresh()
            if urlsplit(self._url).netloc and (urlsplit(url).netloc == urlsplit(self._url).netloc):
                if self._url.rstrip("/") == url.rstrip("/") or not self._url.startswith("about:"):
                    break
        time.sleep(0.4)
        self._refresh()

    def wait(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))
        self._refresh()

    def refresh(self) -> None:
        app = self._require_app()
        with self._quiet():
            app.press_key("f5" if sys.platform == "win32" else "cmd+r" if sys.platform == "darwin" else "ctrl+r", window=0)
        time.sleep(0.8)
        self._refresh()

    def _require_app(self) -> Any:
        if self._app is None:
            raise RuntimeError("browser is not started")
        return self._app

    def _viewport(self) -> tuple[float, float]:
        """The page's CSS size, asked once per window size: it is what a normalized point is measured against."""
        if self._viewport_size is None or self._viewport_for != self._size:
            found = (0.0, 0.0)
            if self._cdp is not None:
                try:
                    size = self._cdp.viewport()
                except Exception:
                    size = None
                if size:
                    found = (size[0], size[1])
            self._viewport_size = found
            self._viewport_for = self._size
        return self._viewport_size

    def _image_point(self, match: ElementMatch) -> tuple[int, int]:
        """Where a page point lands in the delivered window image.

        The image is in device pixels and the page in CSS ones, so the point scales by their ratio: on a 200%
        display, treating the two as one unit lands hundreds of pixels from what was aimed at.
        """
        width, height = self._size
        content_w, content_h = max(1, width - 64), max(1, height - 38)
        rect = match.rect or {}
        inner_w, inner_h = float(rect.get("innerW") or 0), float(rect.get("innerH") or 0)
        if not (inner_w and inner_h):
            inner_w, inner_h = self._viewport()
        if not (inner_w and inner_h):
            # No page size to go by: the image is all there is, which is the answer on an unscaled display.
            x, y = match.point
            return round(x * content_w), round(y * content_h)
        scale = content_w / inner_w
        # Delivered window images carry 64/38 px ruler margins; the page sits inside that content area, below the
        # window's own top edge.
        left = max(0.0, (content_w - inner_w * scale) / 2)
        top = max(0.0, content_h - inner_h * scale)
        x, y = (float(rect.get("x") or 0), float(rect.get("y") or 0)) if rect else (match.point[0] * inner_w, match.point[1] * inner_h)
        return round(x * scale + left), round(y * scale + top)

    def click(self, match: ElementMatch) -> None:
        app = self._require_app()
        if match.rect and match.rect.get("x") is not None and match.rect.get("innerW"):
            px, py = self._image_point(match)
            with self._quiet():
                app.click(at=app.point((px, py), window=0), window=0)
        elif match.element_id and match.element_id.startswith("n:"):
            number = int(match.element_id[2:])
            with self._quiet():
                app.element(number).click()
        else:
            px, py = self._image_point(match)
            with self._quiet():
                app.click(at=app.point((px, py), window=0), window=0)
        time.sleep(0.25)
        self._refresh()

    def type_into(self, match: ElementMatch, text: str) -> None:
        """Click the resolved target (real mouse) and type with the focused window's keyboard."""
        app = self._require_app()
        self.click(match)
        with self._quiet():
            app.type_text(text, window=0)
        time.sleep(0.15)
        self._refresh()

    def type_text(self, text: str) -> None:
        app = self._require_app()
        with self._quiet():
            app.type_text(text, window=0)
        self._refresh()

    def press(self, key: str) -> None:
        app = self._require_app()
        with self._quiet():
            # Named, like typing: the driver sends a key to the window an observation delivered, and an app-wide
            # press before any click has no such window and refuses.
            app.press_key(key, window=0)
        time.sleep(0.2)
        self._refresh()

    def scroll(self, direction: str, amount: int) -> None:
        app = self._require_app()
        pages = max(0.2, min(10.0, amount / 500.0))
        with self._quiet():
            app.scroll(direction, pages=pages)
        time.sleep(0.2)
        self._refresh()

    def select(self, match: ElementMatch, value: str) -> None:
        app = self._require_app()
        self.click(match)
        # Best effort for native HTML selects: type the option's text and confirm with Enter.
        with self._quiet():
            app.type_text(value, window=0)
            app.press_key("enter", window=0)
        time.sleep(0.2)
        self._refresh()

    def upload(self, match: ElementMatch, path: str) -> None:
        selector = (match.rect or {}).get("selector") if match.matched_kind == "selector" else None
        if not selector or self._cdp is None:
            raise NotImplementedError(
                "File inputs need a selector locator (resolved through read-only CDP); native file pickers are not automated"
            )
        if not self._cdp.set_file_input(str(selector), path):
            raise RuntimeError(f"could not find file input {selector!r} through CDP")
        time.sleep(0.2)
        self._refresh()

    def download(self, match: ElementMatch, save_as: str | None = None) -> str | None:
        downloads = self._profile_dir / "Downloads" if self._profile_dir is not None else None
        before = {item.name: item.stat().st_mtime_ns for item in downloads.glob("*")} if downloads and downloads.is_dir() else {}
        self.click(match)
        if downloads is None:
            return None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            time.sleep(0.3)
            for item in downloads.glob("*"):
                if item.is_file() and before.get(item.name) != item.stat().st_mtime_ns:
                    if save_as:
                        target = Path(save_as)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(item), str(target))
                        return str(target)
                    return str(item)
        return None

    def read_value(self, match: ElementMatch) -> str:
        selector = (match.rect or {}).get("selector")
        if selector and self._cdp is not None:
            try:
                value = self._cdp.evaluate(
                    f"(() => {{ const e = document.querySelector({json.dumps(selector)}); "
                    "return e ? (e.value !== undefined ? String(e.value) : (e.innerText || '')) : ''; })()"
                )
                if isinstance(value, str):
                    return value
            except Exception:
                pass
        if match.element_id and match.element_id.startswith("n:"):
            number = int(match.element_id[2:])
            for element in self._elements:
                if element.number == number:
                    return element.value
        return ""

    def fixture(self, name: str) -> None:
        action = self._fixtures.get(name)
        if action is None:
            raise KeyError(f"unknown testing fixture {name!r}")
        action()
