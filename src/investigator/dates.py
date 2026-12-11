"""Whether a period is actually written in the question.

A model can return a well-formed, in-range week that the analyst never mentioned. Every
total would then reconcile for the wrong week. So the server accepts a proposed period only
when the question names it: both ISO dates, a day and month for each end, "the week of"
a named day, or a whole named month. Anything less asks for the period instead.
"""

import calendar
import re
from datetime import date, timedelta

from investigator.domain import DateWindow

MONTH_NAMES = {
    number: (calendar.month_name[number].lower(), calendar.month_abbr[number].lower())
    for number in range(1, 13)
}
ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
YEAR = re.compile(r"\b(20\d{2})\b")


def names_day(day: date, text: str) -> bool:
    """`2020-12-21`, `21 December`, `21st of Dec` or `December 21`."""
    if day.isoformat() in text:
        return True
    month = "(?:" + "|".join(MONTH_NAMES[day.month]) + r")\.?"
    number = rf"0?{day.day}(?:st|nd|rd|th)?"
    return bool(re.search(rf"\b{number}\s+(?:of\s+)?{month}\b|\b{month}\s+{number}\b", text))


def names_month(window: DateWindow, text: str) -> bool:
    """The window is one whole calendar month, named in the question."""
    start, end = window.start, window.end
    last = calendar.monthrange(start.year, start.month)[1]
    if start.day != 1 or end != start.replace(day=last):
        return False
    return any(re.search(rf"\b{name}\b", text) for name in MONTH_NAMES[start.month])


def grounded(window: DateWindow, question: str) -> bool:
    text = question.lower()
    years = {int(year) for year in YEAR.findall(text)}
    if years and window.start.year not in years and window.end.year not in years:
        return False
    if names_month(window, text):
        return True
    if not names_day(window.start, text):
        return False
    week = window.end == window.start + timedelta(days=6) and "week" in text
    return names_day(window.end, text) or week


def explicit_range(question: str) -> DateWindow | None:
    """Exactly two ISO dates, in order: the deterministic reading for the fixture planner."""
    found = ISO_DATE.findall(question)
    if len(found) != 2:
        return None
    try:
        start, end = (date(int(y), int(m), int(d)) for y, m, d in found)
        return DateWindow(start, end)
    except ValueError:
        return None
