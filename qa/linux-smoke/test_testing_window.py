"""Check the testing-window trial with a simulated window list before using the X server."""

import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from PIL import Image

import testing_window as trial


def window(title="openSkydive Testing", width=1180, height=800, viewable=True) -> dict:
    return {"title": title, "width": width, "height": height, "viewable": viewable, "rx": 370, "ry": 140}


def listed(*windows: dict):
    return patch.object(trial.ring, "read", return_value=list(windows))


def test_finds_the_workspace_and_no_other_window() -> None:
    with listed(window(), {"title": "openSkydive", "width": 420, "height": 90, "viewable": True, "rx": 0, "ry": 0}):
        found = trial.workspace(Mock())
        assert found and found["title"] == "openSkydive Testing"
    with listed(window(title="openSkydive 测试")):
        assert trial.workspace(Mock())["title"] == "openSkydive 测试"
    for other in [
        window(viewable=False),  # built but not shown
        window(width=800),  # too small to be the workspace: some other window
        window(title="openSkydive alarm"),  # a reminder
        window(title="Firefox"),  # not ours at all
    ]:
        with listed(other):
            assert trial.workspace(Mock()) is None, other["title"]


def test_a_window_that_painted_is_told_from_a_blank_one() -> None:
    plain = Image.new("RGB", (10, 10), color=(12, 34, 56))
    with patch.object(trial.ImageGrab, "grab", return_value=plain):
        assert not trial.painted(window(width=10, height=10))
    drawn = plain.copy()
    drawn.paste(Image.new("RGB", (4, 4), color=(200, 200, 200)), (3, 3))
    with patch.object(trial.ImageGrab, "grab", return_value=drawn):
        assert trial.painted(window(width=10, height=10))
    # More colours than the count allows is the same answer as many colours: the page is there.
    busy = Mock()
    busy.convert.return_value.getcolors.return_value = None
    with patch.object(trial.ImageGrab, "grab", return_value=busy):
        assert trial.painted(window())
        trial.ImageGrab.grab.assert_called_with((370, 140, 1550, 940), xdisplay="")


def test_the_trial_reports_the_window_and_gives_up_early_without_it() -> None:
    desk = Mock()
    with patch.object(trial, "workspace", return_value=None), patch.object(trial, "STARTS_S", 1):
        assert trial.check(desk) == [(False, "the testing window did not open within 1s")]
    desk.start.assert_called_once()
    shown = window()
    with patch.object(trial, "workspace", return_value=shown), patch.object(trial, "painted", return_value=True):
        ok, words = trial.check(desk)[0]
        assert ok and "1180x800" in words
    with patch.object(trial, "workspace", return_value=shown), patch.object(trial, "painted", return_value=False):
        assert trial.check(desk)[1] == (False, "the workspace painted its page")


def test_trial_requires_an_app_and_leaves_the_log_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    logs = tmp_path / "app" / "logs"
    with patch.object(trial, "require_test_display"), patch.object(trial.ring, "X"), patch.object(trial, "check", return_value=[(True, "ok")]):
        monkeypatch.setattr(sys, "argv", ["testing_window", "--out", str(logs)])
        with pytest.raises(SystemExit) as missing:
            trial.main()
        assert missing.value.code == 2
        monkeypatch.setattr(sys, "argv", ["testing_window", "--app", "demo", "--out", str(logs)])
        assert trial.main() == 0
        assert logs.is_dir()
        # A failed check is the trial's own failure, so CI sees it.
        with patch.object(trial, "check", return_value=[(False, "no window")]):
            assert trial.main() == 1
