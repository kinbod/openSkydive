"""Element coverage: which controls each page showed during a run, and which of them were never operated."""

from openskydive_bridge.testing.coverage import ElementCoverage


class Lister:
    def __init__(self, elements, *, fail=False):
        self.elements = elements
        self.fail = fail
        self.calls = 0

    def list_interactive_elements(self):
        self.calls += 1
        if self.fail:
            raise RuntimeError("cdp gone")
        return self.elements


def element(selector, role="button", name=None, tag=None):
    return {"selector": selector, "tag": tag or ("a" if role == "link" else "button"), "role": role, "name": name or selector}


def test_pages_group_without_their_query_and_missing_is_seen_minus_operated():
    coverage = ElementCoverage()
    logo = element("#logo", "link", "Home", "a")
    login = element("#login", "link", "Login", "a")
    search = element("#q", "textbox", "Search", "input")
    nxt = element("#next", "link", "Next", "a")
    coverage.snapshot(Lister([logo, login, search]), "https://app.test/?page=1")
    coverage.snapshot(Lister([logo, login, nxt]), "https://app.test/?page=2")
    # A click the page recorded carries the URL it happened on; an action without one counts on the page given.
    coverage.operated_actions(
        "https://app.test/",
        [
            {"kind": "click", "selector": "#next", "url": "https://app.test/?page=2"},
            {"kind": "type", "selector": "#q", "valueLength": "3"},
            {"kind": "press", "key": "Enter"},
            {"kind": "click"},
        ],
    )
    coverage.operated("https://app.test/?page=1", "#login")
    assert coverage.report() == [{"url": "https://app.test/", "seen": 4, "operated": 3, "missing": [logo]}]


def test_snapshot_tolerates_adapters_that_cannot_list_or_fail_and_bounds_the_missing_list():
    class NoLister:
        pass

    coverage = ElementCoverage()
    coverage.snapshot(NoLister(), "https://app.test/")
    coverage.snapshot(Lister([], fail=True), "https://app.test/")
    assert coverage.report() == []

    many = [element(f"#e{i}") for i in range(60)]
    coverage.snapshot(Lister([*many, {"selector": ""}, "junk"]), "https://app.test/")
    page = coverage.report()[0]
    assert page["seen"] == 60
    assert len(page["missing"]) == ElementCoverage.MISSING_MAX == 50
    assert page["missing"][0]["selector"] == "#e0"

    # A page where everything was operated is still listed, with nothing missing.
    for item in many:
        coverage.operated("https://app.test/", item["selector"])
    assert coverage.report()[0] == {"url": "https://app.test/", "seen": 60, "operated": 60, "missing": []}
