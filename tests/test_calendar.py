"""Tests for LissyCalendar event logic (T3)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.util import dt as dt_util

from custom_components.lissy.calendar import LissyCalendar

LOANS = [
    {
        "media_id": "111",
        "media_type": "book",
        "title": "Book One",
        "due_date": "30.06.2026",
        "note": "",
    },
    {
        "media_id": "222",
        "media_type": "dvd",
        "title": "DVD Two",
        "due_date": "15.07.2026",
        "note": "",
    },
    {
        "media_id": "333",
        "media_type": "book",
        "title": "No Date",
        "due_date": "not a date",
        "note": "",
    },
]


def _calendar(data):
    coordinator = MagicMock()
    coordinator.data = data
    entry = SimpleNamespace(entry_id="e1", title="Lissy (12345)")
    return LissyCalendar(coordinator, entry)


def _local_day(year: int, month: int, day: int, hour: int = 0) -> datetime:
    """Return an aware local datetime for calendar range boundaries."""
    return dt_util.start_of_local_day(date(year, month, day)) + timedelta(hours=hour)


def test_all_events_skips_unparseable_dates():
    cal = _calendar(LOANS)
    events = cal._all_events()
    assert len(events) == 2  # the "not a date" loan is dropped
    assert {e.summary for e in events} == {"Book One", "DVD Two"}


def test_event_returns_current_event_today(freezer):
    freezer.move_to(_local_day(2026, 6, 30, 12))
    cal = _calendar(LOANS)
    assert cal.event.summary == "Book One"
    assert cal.event.start == date(2026, 6, 30)


def test_event_returns_next_upcoming_event(freezer):
    freezer.move_to(_local_day(2026, 7, 1, 12))
    cal = _calendar(LOANS)
    assert cal.event.summary == "DVD Two"
    assert cal.event.start == date(2026, 7, 15)


def test_event_none_when_all_events_are_past(freezer):
    freezer.move_to(_local_day(2026, 7, 16, 12))
    cal = _calendar(LOANS)
    assert cal.event is None


def test_event_none_when_empty():
    assert _calendar([]).event is None


async def test_get_events_filters_window(hass):
    cal = _calendar(LOANS)
    # Window covering only the first due date.
    events = await cal.async_get_events(
        hass, _local_day(2026, 6, 1), _local_day(2026, 7, 1)
    )
    assert [e.summary for e in events] == ["Book One"]


async def test_get_events_bounds_are_exclusive(hass):
    """An event starting exactly at end_date stays outside the range."""
    cal = _calendar(LOANS)

    # DVD Two starts on 2026-07-15, so a window ending at midnight
    # does not include it.
    events = await cal.async_get_events(
        hass, _local_day(2026, 6, 1), _local_day(2026, 7, 15)
    )
    assert [e.summary for e in events] == ["Book One"]

    # The same window ending later on 2026-07-15 does include it.
    events = await cal.async_get_events(
        hass, _local_day(2026, 6, 1), _local_day(2026, 7, 15, 12)
    )
    assert [e.summary for e in events] == ["Book One", "DVD Two"]

    # A window starting exactly at the end of Book One excludes it.
    events = await cal.async_get_events(
        hass, _local_day(2026, 7, 1), _local_day(2026, 7, 31)
    )
    assert [e.summary for e in events] == ["DVD Two"]


async def test_get_events_are_sorted_by_start(hass):
    reversed_loans = [LOANS[1], LOANS[0]]
    cal = _calendar(reversed_loans)
    events = await cal.async_get_events(
        hass, _local_day(2026, 6, 1), _local_day(2026, 7, 31)
    )
    assert [e.summary for e in events] == ["Book One", "DVD Two"]


async def test_get_events_empty_list(hass):
    """An empty loan list yields no events."""
    cal = _calendar([])
    events = await cal.async_get_events(
        hass, _local_day(2026, 6, 1), _local_day(2026, 7, 1)
    )
    assert events == []
