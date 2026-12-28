"""Configured YAML test cases: model, validation and serialization."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

import yaml

ACTIONS = ("goto", "wait", "refresh", "click", "type", "press", "scroll", "select", "upload", "download", "ai", "assert", "fixture")
LOCATOR_KINDS = ("text", "role", "selector", "visual", "point")
CHECK_KINDS = ("url", "title", "visibleText", "textVisible", "elementVisible", "elementValue", "aiVisual")
WAIT_UNTIL_KEYS = ("url", "text", "selector")
PRIORITIES = ("P0", "P1", "P2", "P3")
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_.-]*)\s*\}\}")


class CaseValidationError(ValueError):
    """A test case or step is not valid."""

    def __init__(self, message: str, path: str = ""):
        self.path = path
        super().__init__(f"{path}: {message}" if path else message)


def _require(condition: bool, message: str, path: str) -> None:
    if not condition:
        raise CaseValidationError(message, path)


def _string(raw: Any, path: str, *, allow_empty: bool = False) -> str:
    _require(isinstance(raw, str), "must be a string", path)
    if not allow_empty:
        _require(bool(raw.strip()), "must not be empty", path)
    return raw


def _mapping(raw: Any, path: str) -> Mapping[str, Any]:
    _require(isinstance(raw, Mapping), "must be a mapping", path)
    return raw


def _known_keys(raw: Mapping[str, Any], known: tuple[str, ...], path: str) -> None:
    unknown = [key for key in raw if key not in known]
    _require(not unknown, f"unknown field(s): {', '.join(map(str, unknown))}", path)


def _number(raw: Any, path: str, *, minimum: float | None = None, maximum: float | None = None) -> float:
    _require(isinstance(raw, (int, float)) and not isinstance(raw, bool), "must be a number", path)
    value = float(raw)
    if minimum is not None:
        _require(value >= minimum, f"must be at least {minimum}", path)
    if maximum is not None:
        _require(value <= maximum, f"must be at most {maximum}", path)
    return value


def _wait_until(raw: Any, path: str) -> dict[str, Any]:
    """A condition for a wait step: the step ends once every listed condition holds."""
    data = _mapping(raw, path)
    _known_keys(data, WAIT_UNTIL_KEYS, path)
    _require(bool(data), f"until needs at least one of {', '.join(WAIT_UNTIL_KEYS)}", path)
    until: dict[str, Any] = {}
    if "url" in data:
        url = data["url"]
        if isinstance(url, Mapping):
            _known_keys(url, ("equals", "contains", "regex"), f"{path}.url")
            _require(len(url) == 1, "url needs exactly one of equals, contains or regex", f"{path}.url")
            until["url"] = {key: _string(value, f"{path}.url.{key}") for key, value in url.items()}
        else:
            until["url"] = _string(url, f"{path}.url")
    if "text" in data:
        until["text"] = _string(data["text"], f"{path}.text")
    if "selector" in data:
        until["selector"] = _string(data["selector"], f"{path}.selector")
    return until


@dataclass(frozen=True)
class Locator:
    """How a deterministic step finds its target. The real action still uses GUI input."""

    kind: str
    value: str | None = None  # text, selector, visual description, or role name
    name: str | None = None  # accessible name for role
    exact: bool = False
    nth: int = 0
    x: float | None = None  # normalized 0..1 for point
    y: float | None = None
    fallback: tuple["Locator", ...] = ()

    def to_dict(self) -> dict[str, Any]:
        if self.kind == "point":
            data: dict[str, Any] = {"point": {"x": self.x, "y": self.y}}
        else:
            data = {self.kind: self.value}
        if self.kind == "role" and self.name is not None:
            data["name"] = self.name
        if self.exact:
            data["exact"] = True
        if self.nth:
            data["nth"] = self.nth
        if self.fallback:
            data["fallback"] = [item.to_dict() for item in self.fallback]
        return data

    def describe(self) -> str:
        if self.kind == "role":
            return f"role={self.value!r}" + (f" name={self.name!r}" if self.name else "")
        if self.kind == "point":
            return f"point=({self.x}, {self.y})"
        return f"{self.kind}={self.value!r}"


def locator_from_dict(raw: Any, path: str = "target") -> Locator:
    data = _mapping(raw, path)
    allowed = {"text", "role", "selector", "visual", "point", "name", "exact", "nth", "fallback"}
    _known_keys(data, tuple(allowed), path)
    kinds = [kind for kind in LOCATOR_KINDS if kind in data]
    _require(len(kinds) == 1, "must name exactly one locator: text, role, selector, visual or point", path)
    kind = kinds[0]
    exact = data.get("exact", False)
    _require(isinstance(exact, bool), "exact must be true or false", f"{path}.exact")
    nth = data.get("nth", 0)
    _require(isinstance(nth, int) and not isinstance(nth, bool) and nth >= 0, "nth must be a non-negative integer", f"{path}.nth")
    fallback_raw = data.get("fallback", [])
    _require(isinstance(fallback_raw, list), "fallback must be a list of locators", f"{path}.fallback")
    fallback: list[Locator] = []
    for index, item in enumerate(fallback_raw):
        nested = dict(_mapping(item, f"{path}.fallback[{index}]"))
        if "fallback" in nested:
            raise CaseValidationError("nested fallback is not supported", f"{path}.fallback[{index}].fallback")
        fallback.append(locator_from_dict(nested, f"{path}.fallback[{index}]"))

    if kind == "point":
        point = _mapping(data.get("point"), f"{path}.point")
        _known_keys(point, ("x", "y"), f"{path}.point")
        x = _number(point.get("x"), f"{path}.point.x", minimum=0.0, maximum=1.0)
        y = _number(point.get("y"), f"{path}.point.y", minimum=0.0, maximum=1.0)
        return Locator(kind=kind, x=x, y=y, fallback=tuple(fallback))
    if kind == "role":
        role = _string(data.get("role"), f"{path}.role")
        name = data.get("name")
        if name is not None:
            name = _string(name, f"{path}.name")
        _require("exact" not in data or kind in ("text",), "exact applies only to text locators", f"{path}.exact")
        return Locator(kind=kind, value=role, name=name, nth=nth, fallback=tuple(fallback))
    value = _string(data.get(kind), f"{path}.{kind}")
    if kind in ("selector", "visual"):
        _require("exact" not in data, f"exact applies only to text locators", f"{path}.exact")
    return Locator(kind=kind, value=value, exact=exact, nth=nth, fallback=tuple(fallback))


@dataclass(frozen=True)
class Check:
    kind: str
    value: Any = None
    locator: Locator | None = None
    exact: bool = False

    def to_dict(self) -> dict[str, Any]:
        if self.kind in ("url", "title"):
            return {self.kind: self.value}
        if self.kind in ("visibleText", "textVisible"):
            return {self.kind: {"value": self.value, "exact": True} if self.exact else self.value}
        if self.kind == "elementVisible":
            return {self.kind: self.locator.to_dict() if self.locator else None}
        if self.kind == "elementValue":
            return {self.kind: {"target": self.locator.to_dict() if self.locator else None, "value": self.value, "exact": self.exact}}
        if self.kind == "aiVisual":
            return {self.kind: self.value}
        return {self.kind: self.value}


def check_from_dict(raw: Any, path: str) -> Check:
    data = _mapping(raw, path)
    _require(len(data) == 1, "a check must have exactly one kind", path)
    kind, value = next(iter(data.items()))
    _require(kind in CHECK_KINDS, f"unknown check '{kind}'; use one of {', '.join(CHECK_KINDS)}", path)
    if kind in ("url", "title"):
        if isinstance(value, Mapping):
            allowed = {"equals", "exact", "contains", "regex"}
            _known_keys(value, tuple(allowed), path)
            _require(len(value) == 1, "url/title check takes one of equals, contains or regex", path)
            for matcher, expected in value.items():
                _require(isinstance(expected, str), f"{matcher} must be a string", f"{path}.{kind}")
            return Check(kind=kind, value=dict(value))
        return Check(kind=kind, value=_string(value, f"{path}.{kind}"))
    if kind in ("visibleText", "textVisible"):
        if isinstance(value, Mapping):
            _known_keys(value, ("value", "exact"), path)
            text = _string(value.get("value"), f"{path}.{kind}.value")
            exact = value.get("exact", False)
            _require(isinstance(exact, bool), "exact must be true or false", f"{path}.{kind}.exact")
            return Check(kind=kind, value=text, exact=exact)
        return Check(kind=kind, value=_string(value, f"{path}.{kind}"))
    if kind == "elementVisible":
        return Check(kind=kind, locator=locator_from_dict(value, f"{path}.{kind}"))
    if kind == "elementValue":
        spec = _mapping(value, f"{path}.{kind}")
        _known_keys(spec, ("target", "value", "exact"), f"{path}.{kind}")
        locator = locator_from_dict(spec.get("target"), f"{path}.{kind}.target")
        expected = spec.get("value")
        _require(isinstance(expected, (str, int, float, bool)), "elementValue needs a value", f"{path}.{kind}.value")
        exact = spec.get("exact", True)
        _require(isinstance(exact, bool), "exact must be true or false", f"{path}.{kind}.exact")
        return Check(kind=kind, value=expected, locator=locator, exact=exact)
    return Check(kind=kind, value=_string(value, f"{path}.{kind}"))


@dataclass(frozen=True)
class Learned:
    """A deterministic target an ai step learned from a passed run; the engine tries it before asking the model."""

    target: Locator

    def to_dict(self) -> dict[str, Any]:
        return {"target": self.target.to_dict()}


@dataclass(frozen=True)
class Step:
    id: str
    action: str
    title: str = ""
    url: str | None = None
    target: Locator | None = None
    text: str | None = None
    key: str | None = None
    instruction: str | None = None
    checks: tuple[Check, ...] = ()
    params: Mapping[str, Any] = field(default_factory=dict)
    timeout: float | None = None
    optional: bool = False
    retries: int = 0
    learned: Learned | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "action": self.action}
        if self.title:
            data["title"] = self.title
        if self.url is not None:
            data["url"] = self.url
        if self.target is not None:
            data["target"] = self.target.to_dict()
        if self.text is not None:
            data["text"] = self.text
        if self.key is not None:
            data["key"] = self.key
        if self.instruction is not None:
            data["instruction"] = self.instruction
        if self.checks:
            data["checks"] = [check.to_dict() for check in self.checks]
        for name, value in self.params.items():
            data[name] = value
        if self.timeout is not None:
            data["timeout"] = self.timeout
        if self.optional:
            data["optional"] = True
        if self.retries:
            data["retries"] = self.retries
        if self.learned is not None:
            data["learned"] = self.learned.to_dict()
        return data

    @classmethod
    def from_dict(cls, raw: Any, index: int, path: str) -> "Step":
        data = _mapping(raw, path)
        action = _string(data.get("action"), f"{path}.action")
        _require(action in ACTIONS, f"unknown action '{action}'; use one of {', '.join(ACTIONS)}", f"{path}.action")
        step_id = data.get("id", f"step-{index}")
        step_id = _string(step_id, f"{path}.id")
        _require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", step_id)), "id must contain only letters, digits, '.', '_' or '-'", f"{path}.id")
        title = data.get("title", action)
        title = _string(title, f"{path}.title", allow_empty=True)
        timeout = data.get("timeout")
        if timeout is not None:
            timeout = _number(timeout, f"{path}.timeout", minimum=0)
        optional = data.get("optional", False)
        _require(isinstance(optional, bool), "optional must be true or false", f"{path}.optional")
        retries = data.get("retries", 0)
        _require(isinstance(retries, int) and not isinstance(retries, bool) and retries >= 0, "retries must be a whole number of 0 or more", f"{path}.retries")

        target = data.get("target")
        locator = locator_from_dict(target, f"{path}.target") if target is not None else None
        url = data.get("url")
        if url is not None:
            url = _string(url, f"{path}.url")
        text = data.get("text")
        if text is not None:
            _require(isinstance(text, str), "text must be a string", f"{path}.text")
        key = data.get("key")
        if key is not None:
            key = _string(key, f"{path}.key")
        instruction = data.get("instruction")
        if instruction is not None:
            instruction = _string(instruction, f"{path}.instruction")
        learned: Learned | None = None
        raw_learned = data.get("learned")
        if raw_learned is not None:
            _require(action == "ai", "learned is only allowed on ai steps", f"{path}.learned")
            learned_data = _mapping(raw_learned, f"{path}.learned")
            _require(set(learned_data) == {"target"}, "learned must have exactly one field: target", f"{path}.learned")
            learned = Learned(target=locator_from_dict(learned_data["target"], f"{path}.learned.target"))
        checks: list[Check] = []
        raw_checks = data.get("checks")
        if raw_checks is not None:
            _require(isinstance(raw_checks, list), "checks must be a list", f"{path}.checks")
            # A check on a step that acts would run after the action was sent, and a retry would send it again.
            _require(action == "assert", "checks are only allowed on assert steps", f"{path}.checks")
            _require(bool(raw_checks), "checks must not be empty", f"{path}.checks")
            checks = [check_from_dict(item, f"{path}.checks[{at}]") for at, item in enumerate(raw_checks)]
        base_keys = {"id", "action", "title", "url", "target", "text", "key", "instruction", "checks", "timeout", "optional", "retries", "learned"}
        allowed_params = {
            "wait": {"seconds", "value", "until"},
            "scroll": {"direction", "amount"},
            "select": {"value"},
            "upload": {"path"},
            "download": {"saveAs"},
            "fixture": {"name"},
        }.get(action, set())
        extra = [name for name in data if name not in base_keys and name not in allowed_params]
        _require(not extra, f"unknown field(s): {', '.join(extra)}", path)
        params = {name: value for name, value in data.items() if name not in base_keys}

        if action == "goto":
            _require(url is not None, "goto needs url", f"{path}.url")
        elif action == "wait":
            if "until" in params:
                _require("seconds" not in params and "value" not in params, "wait uses either until or seconds, not both", f"{path}.until")
                params = {"until": _wait_until(params["until"], f"{path}.until")}
            else:
                seconds = params.get("seconds", params.get("value", 0))
                params = {"seconds": _number(seconds, f"{path}.seconds", minimum=0)}
        elif action == "click":
            _require(locator is not None, "click needs target", f"{path}.target")
        elif action == "type":
            _require(text is not None, "type needs text", f"{path}.text")
        elif action == "press":
            _require(key is not None, "press needs key", f"{path}.key")
        elif action == "scroll":
            direction = params.get("direction", "down")
            _require(direction in ("up", "down", "left", "right"), "direction must be up, down, left or right", f"{path}.direction")
            params["direction"] = direction
            params.setdefault("amount", 500)
            _require(isinstance(params["amount"], int) and params["amount"] > 0, "amount must be a positive integer", f"{path}.amount")
        elif action == "select":
            _require(locator is not None, "select needs target", f"{path}.target")
            _require("value" in params, "select needs value", f"{path}.value")
        elif action == "upload":
            _require(locator is not None, "upload needs target", f"{path}.target")
            _require(isinstance(params.get("path"), str) and params["path"], "upload needs path", f"{path}.path")
        elif action == "download":
            _require(locator is not None, "download needs target", f"{path}.target")
        elif action == "ai":
            _require(instruction is not None, "ai needs instruction", f"{path}.instruction")
        elif action == "assert":
            _require(bool(checks), "assert needs at least one check", f"{path}.checks")
        elif action == "fixture":
            _require(isinstance(params.get("name"), str) and params["name"], "fixture needs name", f"{path}.name")

        return cls(
            id=step_id,
            action=action,
            title=title,
            url=url,
            target=locator,
            text=text,
            key=key,
            instruction=instruction,
            checks=tuple(checks),
            params=dict(params),
            timeout=timeout,
            optional=optional,
            retries=retries,
            learned=learned,
        )


@dataclass(frozen=True)
class TestCase:
    id: str
    name: str
    description: str = ""
    tags: tuple[str, ...] = ()
    priority: str = "P2"
    base_url: str = ""
    browser: str = "chrome"
    profile: str = "fresh"
    variables: Mapping[str, str] = field(default_factory=dict)
    setup: tuple[Step, ...] = ()
    steps: tuple[Step, ...] = ()
    teardown: tuple[Step, ...] = ()
    timeout: float = 120.0
    on_failure: str = "stop"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"version": 1, "id": self.id, "name": self.name}
        if self.description:
            data["description"] = self.description
        if self.tags:
            data["tags"] = list(self.tags)
        if self.priority != "P2":
            data["priority"] = self.priority
        if self.base_url:
            data["baseUrl"] = self.base_url
        if self.browser != "chrome":
            data["browser"] = self.browser
        if self.profile != "fresh":
            data["profile"] = self.profile
        if self.variables:
            data["variables"] = dict(self.variables)
        if self.setup:
            data["setup"] = [step.to_dict() for step in self.setup]
        data["steps"] = [step.to_dict() for step in self.steps]
        if self.teardown:
            data["teardown"] = [step.to_dict() for step in self.teardown]
        if self.timeout != 120:
            data["timeout"] = self.timeout
        if self.on_failure != "stop":
            data["onFailure"] = self.on_failure
        return data

    @classmethod
    def from_dict(cls, raw: Any, path: str = "case") -> "TestCase":
        data = _mapping(raw, path)
        known = {"version", "id", "name", "description", "tags", "priority", "baseUrl", "base_url", "browser", "profile",
                 "variables", "setup", "steps", "teardown", "timeout", "onFailure", "on_failure"}
        _known_keys(data, tuple(known), path)
        version = data.get("version", 1)
        _require(version == 1, "unsupported case version (expected 1)", f"{path}.version")
        case_id = _string(data.get("id"), f"{path}.id")
        _require(bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", case_id)), "id must contain only letters, digits, '.', '_' or '-'", f"{path}.id")
        name = _string(data.get("name"), f"{path}.name")
        description = data.get("description", "")
        _require(isinstance(description, str), "description must be a string", f"{path}.description")
        tags_raw = data.get("tags", [])
        _require(isinstance(tags_raw, list) and all(isinstance(tag, str) for tag in tags_raw), "tags must be a list of strings", f"{path}.tags")
        priority = data.get("priority", "P2")
        _require(priority in PRIORITIES, f"priority must be one of {', '.join(PRIORITIES)}", f"{path}.priority")
        base_url = data.get("baseUrl", data.get("base_url", ""))
        _require(isinstance(base_url, str), "baseUrl must be a string", f"{path}.baseUrl")
        browser = data.get("browser", "chrome")
        _require(isinstance(browser, str) and browser, "browser must be a string", f"{path}.browser")
        profile = data.get("profile", "fresh")
        _require(isinstance(profile, str) and profile, "profile must be a string", f"{path}.profile")
        variables_raw = data.get("variables", {})
        _require(isinstance(variables_raw, Mapping), "variables must be a mapping", f"{path}.variables")
        variables: dict[str, str] = {}
        for key, value in variables_raw.items():
            _require(isinstance(key, str), "variable name must be a string", f"{path}.variables")
            _require(isinstance(value, (str, int, float, bool)), "variable values must be strings or numbers", f"{path}.variables.{key}")
            variables[key] = str(value)

        def steps_of(field_name: str, required: bool = False) -> tuple[Step, ...]:
            raw_steps = data.get(field_name)
            if raw_steps is None:
                if required:
                    raise CaseValidationError("steps are required", f"{path}.{field_name}")
                return ()
            _require(isinstance(raw_steps, list), "must be a list of steps", f"{path}.{field_name}")
            if required:
                _require(bool(raw_steps), "must contain at least one step", f"{path}.{field_name}")
            return tuple(Step.from_dict(item, index + 1, f"{path}.{field_name}[{index}]") for index, item in enumerate(raw_steps))

        setup = steps_of("setup")
        steps = steps_of("steps", required=True)
        teardown = steps_of("teardown")
        timeout = _number(data.get("timeout", 120), f"{path}.timeout", minimum=0.1)
        on_failure = data.get("onFailure", data.get("on_failure", "stop"))
        _require(on_failure in ("stop", "continue"), "onFailure must be stop or continue", f"{path}.onFailure")
        ids = [step.id for group in (setup, steps, teardown) for step in group]
        duplicates = sorted({step_id for step_id in ids if ids.count(step_id) > 1})
        _require(not duplicates, f"duplicate step id(s): {', '.join(duplicates)}", path)
        return cls(
            id=case_id,
            name=name,
            description=description,
            tags=tuple(tags_raw),
            priority=priority,
            base_url=base_url,
            browser=browser,
            profile=profile,
            variables=variables,
            setup=setup,
            steps=steps,
            teardown=teardown,
            timeout=timeout,
            on_failure=on_failure,
        )


def load_cases(text: str) -> list[TestCase]:
    """Parse a YAML file: one case, a list of cases, or a mapping with `cases`."""

    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise CaseValidationError(f"invalid YAML: {error}") from error
    if isinstance(document, Mapping) and "cases" in document:
        _known_keys(document, ("cases",), "document")
        items = document["cases"]
        if not isinstance(items, list):
            raise CaseValidationError("cases must be a list", "cases")
        return [TestCase.from_dict(item, f"cases[{index}]") for index, item in enumerate(items)]
    if isinstance(document, list):
        return [TestCase.from_dict(item, f"cases[{index}]") for index, item in enumerate(document)]
    return [TestCase.from_dict(document)]


def load_case(text: str) -> TestCase:
    cases = load_cases(text)
    if len(cases) != 1:
        raise CaseValidationError(f"expected one case, found {len(cases)}")
    return cases[0]


def dump_case(case: TestCase) -> str:
    return yaml.safe_dump(case.to_dict(), sort_keys=False, allow_unicode=True)


def dump_cases(cases: list[TestCase]) -> str:
    if len(cases) == 1:
        return dump_case(cases[0])
    return yaml.safe_dump({"cases": [case.to_dict() for case in cases]}, sort_keys=False, allow_unicode=True)


def substitute(value: Any, variables: Mapping[str, str]) -> Any:
    """Replace `{{name}}` placeholders in strings throughout a step/document."""

    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in variables:
                raise CaseValidationError(f"unknown variable '{name}'")
            return str(variables[name])

        return _PLACEHOLDER.sub(replace, value)
    if isinstance(value, list):
        return [substitute(item, variables) for item in value]
    if isinstance(value, Mapping):
        return {key: substitute(item, variables) for key, item in value.items()}
    return value


def validate_case_text(text: str) -> list[str]:
    """Return all validation errors for editor feedback; an empty list means valid."""

    try:
        load_cases(text)
    except CaseValidationError as error:
        return [str(error)]
    except Exception as error:  # pragma: no cover - defensive for editor input
        return [str(error)]
    return []
