from datetime import date

import pytest

from investigator.domain import ComparisonWindows, DateWindow, WindowError


def window(start: str, end: str) -> DateWindow:
    return DateWindow(date.fromisoformat(start), date.fromisoformat(end))


def test_baseline_is_preceding_equal_length_window() -> None:
    windows = ComparisonWindows.for_focus(window("2021-01-08", "2021-01-14"))
    assert windows.baseline == window("2021-01-01", "2021-01-07")


def test_baseline_crosses_the_year_boundary() -> None:
    windows = ComparisonWindows.for_focus(window("2021-01-01", "2021-01-07"))
    assert windows.baseline == window("2020-12-25", "2020-12-31")


def test_single_day_focus_has_single_day_baseline() -> None:
    windows = ComparisonWindows.for_focus(window("2020-11-02", "2020-11-02"))
    assert windows.baseline == window("2020-11-01", "2020-11-01")


def test_windows_are_disjoint_and_equal_length() -> None:
    windows = ComparisonWindows.for_focus(window("2020-12-10", "2020-12-31"))
    assert windows.baseline.days == windows.focus.days == 22
    assert windows.baseline.end < windows.focus.start


def test_window_counts_both_ends() -> None:
    assert window("2020-12-21", "2020-12-27").days == 7


def test_window_cannot_end_before_it_starts() -> None:
    with pytest.raises(ValueError):
        window("2020-12-27", "2020-12-21")


def test_focus_of_31_days_is_allowed_and_32_is_not() -> None:
    ComparisonWindows.for_focus(window("2021-01-01", "2021-01-31"))
    with pytest.raises(WindowError):
        ComparisonWindows.for_focus(window("2020-12-31", "2021-01-31"))


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2020-11-01", "2020-11-01"),  # baseline would be 2020-10-31
        ("2021-01-31", "2021-02-01"),  # focus runs past the sample
        ("2020-11-10", "2020-11-20"),  # baseline starts 2020-10-30
    ],
)
def test_windows_outside_coverage_are_rejected(start: str, end: str) -> None:
    with pytest.raises(WindowError):
        ComparisonWindows.for_focus(window(start, end))
