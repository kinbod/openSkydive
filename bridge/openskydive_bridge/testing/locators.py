"""Target resolution across text, role, selector, visual and point locators with optional fallback."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .browser import BrowserApp, ElementMatch
from .case_model import Locator


class LocatorError(Exception):
    """No locator in the chain matched the target."""

    def __init__(self, message: str, attempts: list[dict[str, Any]]):
        self.attempts = attempts
        super().__init__(message)


@dataclass(frozen=True)
class ResolvedTarget:
    match: ElementMatch
    used: Locator
    attempts: tuple[dict[str, Any], ...]

    def trace(self) -> dict[str, Any]:
        return {
            "matched": self.used.describe(),
            "point": list(self.match.point),
            "description": self.match.description,
            "element_id": self.match.element_id,
            "rect": self.match.rect,
            "attempts": list(self.attempts),
        }


def _find_one(locator: Locator, browser: BrowserApp) -> ElementMatch | None:
    if locator.kind == "text":
        return browser.find_text(locator.value or "", exact=locator.exact, nth=locator.nth)
    if locator.kind == "role":
        return browser.find_role(locator.value or "", locator.name, nth=locator.nth)
    if locator.kind == "selector":
        return browser.find_selector(locator.value or "", nth=locator.nth)
    if locator.kind == "visual":
        return browser.find_visual(locator.value or "")
    if locator.kind == "point":
        return browser.point(float(locator.x or 0.0), float(locator.y or 0.0))
    raise ValueError(f"unknown locator kind {locator.kind!r}")


def resolve_target(target: Locator, browser: BrowserApp) -> ResolvedTarget:
    """Try the primary locator, then each fallback in order. No silent AI guess is made."""

    chain = (target, *target.fallback)
    attempts: list[dict[str, Any]] = []
    for locator in chain:
        try:
            match = _find_one(locator, browser)
        except Exception as error:  # a failing adapter call must not hide the remaining locators
            attempts.append({"locator": locator.describe(), "matched": False, "error": str(error)})
            continue
        if match is None:
            attempts.append({"locator": locator.describe(), "matched": False})
            continue
        match = ElementMatch(
            point=match.point,
            description=match.description or locator.describe(),
            element_id=match.element_id,
            rect=match.rect,
            matched_kind=locator.kind,
            selector=match.selector,
        )
        attempts.append({"locator": locator.describe(), "matched": True, "description": match.description})
        return ResolvedTarget(match=match, used=locator, attempts=tuple(attempts))
    tried = "; ".join(attempt.get("locator", "?") for attempt in attempts)
    raise LocatorError(f"could not find target: {tried}", attempts)
