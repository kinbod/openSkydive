"""Testing safety policy: origin allowlist, risky-action guard and report/event redaction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping
from urllib.parse import urlsplit

from ..gate import risky_element, risky_words
from ..plan_steps import has_secret_field
from ..redact import MIN_SECRET_LENGTH, Redactor, scrub_tree
from .browser import Observation
from .case_model import Step, TestCase


def origin_of(url: str) -> str:
    parts = urlsplit((url or "").strip())
    if parts.scheme in ("http", "https") and parts.netloc:
        return f"{parts.scheme.lower()}://{parts.netloc.lower()}"
    return ""


def _origin_items(values: Iterable[str] | str) -> list[str]:
    if isinstance(values, str):
        return [line.strip() for line in values.replace(",", "\n").splitlines() if line.strip()]
    return [str(item).strip() for item in values if str(item).strip()]


def unparsed_origins(values: Iterable[str] | str) -> tuple[str, ...]:
    """The allowlist entries that name no origin at all, such as a bare ``host:port`` without a scheme.

    They are reported rather than guessed or dropped: allowing ``http://host`` and ``https://host`` are different
    promises, and an entry that silently disappears turns the guard into a wall that refuses everything.
    """
    return tuple(item for item in _origin_items(values) if not origin_of(item) and "://" not in item)


def normalize_origins(values: Iterable[str] | str) -> tuple[str, ...]:
    items = _origin_items(values)
    origins: list[str] = []
    for item in items:
        origin = origin_of(item) or (item.rstrip("/").lower() if "://" in item else "")
        if origin and origin not in origins:
            origins.append(origin)
    return tuple(sorted(origins))


@dataclass(frozen=True)
class SessionPolicy:
    """The safety boundary shared by configured cases and free exploration."""

    allowed_origins: tuple[str, ...] = ()
    allow_risky: bool = False
    redactor: Redactor = Redactor(())

    def refusal_for_url(self, url: str) -> str | None:
        if not url or url.startswith(("about:", "data:", "blob:", "chrome:", "edge:")):
            return None
        origin = origin_of(url)
        if not origin:
            return None
        if not self.allowed_origins:
            return f"no allowed origins are configured for this run, so {origin} is not allowed"
        if origin not in self.allowed_origins:
            return f"{origin} is outside the allowed origins ({', '.join(self.allowed_origins)})"
        return None

    def refusal_for_step(self, step: Step, case: TestCase | None = None) -> str | None:
        if self.allow_risky:
            return None
        if step.action in ("wait", "refresh", "assert", "scroll", "fixture", "goto"):
            return None
        parts = [step.title or "", step.instruction or ""]
        if step.target is not None:
            for locator in (step.target, *step.target.fallback):
                parts.extend(value for value in (locator.value, locator.name) if value)
        if step.params.get("value") is not None:
            parts.append(str(step.params["value"]))
        text = " ".join(part for part in parts if part)
        if risky_words(text):
            return f"step {step.id!r} ({step.title or step.action}) looks risky; enable allowRisky to permit it"
        if step.target is not None and step.target.value and risky_element(f"{step.title or ''} {step.target.value}".strip()):
            return f"step {step.id!r} targets an element that looks risky; enable allowRisky to permit it"
        return None

    def refusal_for_instruction(self, instruction: str) -> str | None:
        if self.allow_risky:
            return None
        if risky_words(instruction or ""):
            return "the requested action looks risky; enable allowRisky to permit it"
        return None


def keeps_model_io(observation: Observation) -> bool:
    """Whether what a model call was shown may be kept in the report.

    A page with a password field holds the words least wanted in a report that can be uploaded, so a session's
    Record model I/O switch does not reach it: the call still runs and still counts, only its prompt and answer
    are not written down. The driver marks a password field on the element itself (``Protected: true``), in every
    interface language, so this does not depend on what the page is titled.
    """
    return not has_secret_field(observation.text)


def redactor_for(env: Mapping[str, str], extra_secrets: Iterable[str] = ()) -> Redactor:
    values = set(Redactor.from_env(env).secrets)
    for value in extra_secrets:
        text_value = str(value or "").strip()
        if len(text_value) >= MIN_SECRET_LENGTH:
            values.add(text_value)
    token = (env.get("OPENSKYDIVE_BACKEND_TOKEN") or "").strip()
    if len(token) >= MIN_SECRET_LENGTH:
        values.add(token)
    return Redactor(tuple(sorted(values, key=len, reverse=True)))


def secret_variables(cases: Iterable[TestCase]) -> list[str]:
    """Values of case variables whose names suggest secrets (passwords, tokens, keys, OTPs)."""

    found: list[str] = []
    for case in cases:
        for name, value in case.variables.items():
            lowered = name.lower()
            if any(marker in lowered for marker in ("pass", "secret", "token", "key", "otp", "cookie", "auth")):
                if isinstance(value, str) and value.strip():
                    found.append(value)
    return found


def scrub_report(report: Mapping[str, Any], redactor: Redactor) -> dict[str, Any]:
    return scrub_tree(dict(report), redactor.scrub)  # type: ignore[return-value]


def scrub_event(event: Mapping[str, Any], redactor: Redactor) -> dict[str, Any]:
    return scrub_tree(dict(event), redactor.scrub)  # type: ignore[return-value]
