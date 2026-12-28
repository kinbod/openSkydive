"""Which interactive elements each page showed during a run, and which of them were never operated.

The browser adapter lists a page's interactive elements (selector, role and accessible name) through its read-only
CDP channel; the same channel reports what the page received during ai steps. A run that shows a control and never
touches it is a flow nobody tested, so the report lists those per page. Nothing here drives the browser.
"""

from __future__ import annotations

from typing import Any, Mapping
from urllib.parse import urlsplit


def page_key(url: str) -> str:
    """Pages that differ only by query string are one page: a filtered or paginated list is still that list."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    key = f"{parts.scheme}://{parts.netloc}{parts.path}" if parts.scheme else url
    return f"{key}#{parts.fragment}" if parts.fragment else key


class ElementCoverage:
    """Seen elements per page, and the ones that received an action. Safe to share between a case runner and an explorer."""

    MISSING_MAX = 50  # per page in the report; a long page's remaining controls are counted but not listed

    def __init__(self) -> None:
        self._seen: dict[str, dict[str, dict[str, Any]]] = {}
        self._operated: dict[str, set[str]] = {}

    def snapshot(self, browser: Any, url: str) -> None:
        """Remember the interactive elements the page shows now. Adapters that cannot list, or fail to, are skipped."""
        lister = getattr(browser, "list_interactive_elements", None)
        if not callable(lister):
            return
        try:
            elements = lister()
        except Exception:
            return
        page = self._seen.setdefault(page_key(url), {})
        for item in elements if isinstance(elements, list) else []:
            if not isinstance(item, Mapping) or not item.get("selector"):
                continue
            page[str(item["selector"])] = {key: item.get(key) for key in ("selector", "tag", "role", "name")}

    def operated(self, url: str, selector: str | None) -> None:
        if selector:
            self._operated.setdefault(page_key(url), set()).add(selector)

    def operated_actions(self, url: str, actions: list[Mapping[str, Any]]) -> None:
        """Recorded page actions (clicks and typing) count on the page they happened on when the record says so."""
        for action in actions:
            if action.get("kind") not in ("click", "type"):
                continue
            self.operated(str(action.get("url") or url), action.get("selector"))

    def report(self) -> list[dict[str, Any]]:
        """One entry per page, in the order pages were first seen, with the controls nobody operated."""
        out: list[dict[str, Any]] = []
        for page, elements in self._seen.items():
            done = self._operated.get(page, set())
            missing = [element for selector, element in elements.items() if selector not in done]
            out.append(
                {
                    "url": page,
                    "seen": len(elements),
                    "operated": len(elements) - len(missing),
                    "missing": missing[: self.MISSING_MAX],
                }
            )
        return out
