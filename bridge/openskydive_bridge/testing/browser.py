"""Interfaces between the testing engine and a real-GUI browser adapter / AI actor."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Mapping, Protocol, Sequence


@dataclass(frozen=True)
class PageState:
    url: str
    title: str = ""


@dataclass(frozen=True)
class Observation:
    """What a browser adapter observed. Page text and page-supplied error strings are untrusted data."""

    url: str
    title: str = ""
    text: str = ""
    screenshot: bytes = b""
    console_errors: tuple[str, ...] = ()
    network_errors: tuple[str, ...] = ()
    mime: str = "image/png"


@dataclass(frozen=True)
class ElementMatch:
    """A located GUI target. Coordinates are normalized (0..1) within the browser viewport."""

    point: tuple[float, float]
    description: str = ""
    element_id: str | None = None
    rect: dict[str, float] | None = None
    matched_kind: str = ""
    selector: str | None = None  # the page recorder's selector for the element, when the adapter could compute one


@dataclass(frozen=True)
class ModelTrace:
    """What one model call was asked and what it answered, kept short for the report when the session asks for it."""

    purpose: str  # "act" | "judge" | "suggest" | "decide"
    prompt: str = ""
    response: str = ""
    model: str = ""
    PROMPT_CHARS: ClassVar[int] = 2000
    RESPONSE_CHARS: ClassVar[int] = 500

    def __post_init__(self) -> None:
        # Bounded where it is made, so a long page never sits in memory or in the report.
        object.__setattr__(self, "prompt", self.prompt[: self.PROMPT_CHARS])
        object.__setattr__(self, "response", self.response[: self.RESPONSE_CHARS])

    def to_dict(self) -> dict[str, Any]:
        return {"purpose": self.purpose, "prompt": self.prompt, "response": self.response, "model": self.model}


@dataclass(frozen=True)
class ActorResult:
    ok: bool
    note: str = ""
    model_calls: int = 1
    cost_usd: float = 0.0
    data: dict[str, Any] = field(default_factory=dict)
    trace: ModelTrace | None = None


@dataclass(frozen=True)
class JudgeResult:
    passed: bool
    reason: str = ""
    model_calls: int = 1
    cost_usd: float = 0.0
    visual: bool = False  # the judgement was made from the screenshot, not only from page text
    trace: ModelTrace | None = None


@dataclass(frozen=True)
class HealSuggestion:
    """A model's guess at what a step's missing target has become. It goes into the report for a person to keep or ignore;
    it is never executed during the run."""

    found: bool
    locator: dict[str, Any] | None = None  # case YAML form, e.g. {"selector": "#x", "fallback": [{"role": "link", "name": "X"}]}
    reason: str = ""
    model_calls: int = 1
    cost_usd: float = 0.0
    trace: ModelTrace | None = None


class BrowserApp(Protocol):
    """Real browser GUI operations. Implementations click/type through the real desktop."""

    def state(self) -> PageState: ...

    def observe(self) -> Observation: ...

    def page_text(self) -> str:
        """The text a person sees rendered, which the accessibility tree can leave out (a bare label, say).
        Adapters that cannot read it answer nothing, and the visibleText check then trusts the tree alone."""
        return ""

    def goto(self, url: str) -> None: ...

    def wait(self, seconds: float) -> None: ...

    def refresh(self) -> None: ...

    def find_text(self, text: str, *, exact: bool = False, nth: int = 0) -> ElementMatch | None: ...

    def find_role(self, role: str, name: str | None = None, *, nth: int = 0) -> ElementMatch | None: ...

    def find_selector(self, selector: str, *, nth: int = 0) -> ElementMatch | None: ...

    def find_visual(self, description: str) -> ElementMatch | None:
        """The element a picture description names. Raises when this adapter cannot look at pictures at all, so the
        report says that instead of saying the element was not found."""
        ...

    def point(self, x: float, y: float) -> ElementMatch: ...

    def click(self, match: ElementMatch) -> None: ...

    def type_text(self, text: str) -> None: ...

    def press(self, key: str) -> None: ...

    def scroll(self, direction: str, amount: int) -> None: ...

    def select(self, match: ElementMatch, value: str) -> None: ...

    def upload(self, match: ElementMatch, path: str) -> None: ...

    def download(self, match: ElementMatch, save_as: str | None = None) -> str | None: ...

    def read_value(self, match: ElementMatch) -> str: ...

    def fixture(self, name: str) -> None: ...


class AiActor(Protocol):
    """AI actions and visual judgments, normally backed by openSkydive's desktop agent."""

    def act(self, instruction: str, observation: Observation, *, context: Sequence[str] = ()) -> ActorResult: ...

    def judge(self, instruction: str, observation: Observation) -> JudgeResult: ...


def start_recording(browser: BrowserApp) -> None:
    """Ask an adapter that can record what the page received to start, before a model-driven step."""
    start = getattr(browser, "start_recording", None)
    if callable(start):
        start()


def take_recorded_actions(browser: BrowserApp) -> list[dict[str, Any]]:
    """What the page received since start_recording; adapters that cannot record answer nothing."""
    take = getattr(browser, "take_recorded_actions", None)
    if not callable(take):
        return []
    try:
        return [dict(item) for item in (take() or []) if isinstance(item, Mapping)]
    except Exception:
        return []


def recording_state(browser: BrowserApp) -> dict[str, Any]:
    """Why an adapter recorded nothing, as far as it knows. Adapters that cannot say answer nothing."""
    ask = getattr(browser, "recording_state", None)
    if not callable(ask):
        return {}
    try:
        found = ask()
        return dict(found) if isinstance(found, Mapping) else {}
    except Exception:
        return {}


class ArtifactSink(Protocol):
    def add(
        self,
        data: bytes,
        *,
        kind: str,
        filename: str,
        mime: str = "application/octet-stream",
        step_key: str | None = None,
        finding_key: str | None = None,
    ) -> dict[str, Any]: ...
