"""The local locate model as a visual target finder, so a case can name a target by what it looks like.

The adapter takes a callback of ``(description, picture) -> (x, y) | None`` with the point as a fraction of the
viewport. This turns that into a call to the same model the agent's ``locate`` tool uses, and answers in the same
units the adapter's other locators use.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Mapping


class VisualUnavailable(RuntimeError):
    """This machine cannot run the local model, or the picture could not be read.

    Raised rather than answered with None: a step that finds nothing points at the page, while this says the
    runner never looked. The locator chain records it as the reason that attempt failed.
    """


def as_instruction(description: str) -> str:
    """The model is a GUI actor: it was shown screens and asked to click things, so that is the sentence it answers."""
    words = " ".join(description.split())
    if not words:
        return "click the target"
    return words if words.lower().startswith(("click", "tap", "press")) else f"click {words}"


def local_visual_locator(
    env: Mapping[str, str] | None = None,
    *,
    choose: Callable[[Mapping[str, str]], Any] | None = None,
) -> Callable[[str, bytes], tuple[float, float] | None]:
    """A visual locator backed by the local model.

    The model is picked and loaded at the first visual lookup, once, so a session with no visual step never pays
    for it. A point is returned as a fraction of the picture, and nothing is returned when the model's own score
    falls under the floor the agent's locate tool uses -- a guess the agent would not act on is not a target for a
    test either.
    """
    environment = dict(os.environ if env is None else env)
    picked: list[Any] = []

    def backend() -> Any:
        if not picked:
            if choose is None:
                from ..locate_model import choose as pick

                picked.append(pick(environment))
            else:
                picked.append(choose(environment))
        found = picked[0]
        from ..locate_model import Unavailable

        if isinstance(found, Unavailable):
            raise VisualUnavailable(f"the local locate model cannot run here: {found.reason}")
        return found

    def locate(description: str, picture: bytes) -> tuple[float, float] | None:
        from ..locate import min_score
        from ..pixels import Unreadable, decode

        try:
            image = decode(picture)
        except Unreadable as error:
            raise VisualUnavailable(f"the window's picture could not be read: {error}") from error
        point = backend().locate(image, as_instruction(description))
        if point.confidence < min_score(environment):
            return None
        return (point.x / image.width, point.y / image.height)

    return locate
