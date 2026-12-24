from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from ffdo.recorder import schedule
from ffdo.recorder.schedule import Slot, current_week, recording_day, slots


def _utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


def _state(week=16, season_type="regular", season=2026, start="2026-09-09"):
    return {"season": season, "week": week, "season_type": season_type,
            "season_start_date": start}


# Week 16 of 2026: Thursday night, Christmas Day, Sunday and Monday night.
_WEEK_16 = [_utc(2026, 12, 25, 1, 15), _utc(2026, 12, 25, 18, 0),
            _utc(2026, 12, 27, 18, 0), _utc(2026, 12, 29, 1, 15)]


def _names(found, kind):
    return [slot.name for slot in found if slot.kind == kind]


# -- season -----------------------------------------------------------------

def test_an_evening_draft_falls_in_its_own_recording_day():
    now = _utc(2027, 8, 15, 1, 0)

    [slot] = [s for s in slots(now, _state(0, "off", 2027, "2027-09-09"), {})
              if s.opens <= now < s.closes]

    assert recording_day(now) == date(2027, 8, 14)
    assert slot == Slot("season", "season:2027-08-14", _utc(2027, 8, 14, 16),
                        _utc(2027, 8, 15, 16), 2027, None)


def test_season_slots_are_the_last_14_days_and_today():
    names = _names(slots(_utc(2027, 8, 25, 16), {}, {}), "season")

    assert names == [f"season:2027-08-{day}" for day in range(11, 26)]


def test_season_slots_begin_on_august_first():
    assert slots(_utc(2027, 8, 1, 15, 59), {}, {}) == []
    assert _names(slots(_utc(2027, 8, 1, 16), {}, {}), "season") == ["season:2027-08-01"]


def test_season_slots_end_before_the_first_game_day():
    names = _names(slots(_utc(2027, 9, 12, 17), _state(1, start="2027-09-09", season=2027), {}),
                   "season")

    assert names[-1] == "season:2027-09-08"


@pytest.mark.parametrize("state", [_state(18, "off"), {}, _state(start=None, week=0),
                                   _state(start="soon", week=0)],
                         ids=["last year", "none", "no date", "bad date"])
def test_season_slots_without_this_years_start_date_end_in_mid_september(state):
    assert _names(slots(_utc(2027, 8, 20, 17), state, {}), "season")[-1] == "season:2027-08-20"
    assert _names(slots(_utc(2027, 9, 20, 17), state, {}), "season")[-1] == "season:2027-09-14"
    assert slots(_utc(2027, 8, 20, 17), state, {})[-1].season == 2027


@pytest.mark.parametrize("month", range(1, 8))
def test_no_season_slots_from_january_to_july(month):
    assert slots(_utc(2027, month, 20, 17), {}, {}) == []


# -- current week -----------------------------------------------------------

@pytest.mark.parametrize(("now", "expected"), [
    (_utc(2026, 9, 1, 15, 59), None),
    (_utc(2026, 9, 1, 16), 1),  # recording day September 1, eight days before
    (_utc(2026, 9, 10, 17), 1),
    (_utc(2026, 9, 15, 7, 59), 1),
    (_utc(2026, 9, 15, 8), 2),
    (_utc(2026, 12, 22, 7, 59), 15),
    (_utc(2026, 12, 23), 16),
    (_utc(2027, 1, 12, 7, 59), 18),
    (_utc(2027, 1, 12, 8), None),
])
@pytest.mark.parametrize("live", [(3, "pre"), (7, "regular"), (1, "post")])
def test_current_week_follows_the_calendar_whatever_the_live_state_says(now, expected, live):
    assert current_week(now, _state(*live)) == expected


def test_week_one_begins_on_the_tuesday_on_or_before_the_start():
    for start in ("2026-09-08", "2026-09-10", "2026-09-14"):
        assert current_week(_utc(2026, 9, 15, 7, 59), _state(start=start)) == 1
        assert current_week(_utc(2026, 9, 15, 8), _state(start=start)) == 2


@pytest.mark.parametrize("start", [None, "soon", "2027-09-09"])
@pytest.mark.parametrize(("week", "season_type", "expected"), [
    (1, "regular", 1), (18, "regular", 18), (0, "regular", None), (19, "regular", None),
    (3, "post", None), (3, "pre", None),
])
def test_without_this_seasons_start_date_the_live_week_is_used(
        start, week, season_type, expected):
    assert current_week(_utc(2026, 12, 20), _state(week, season_type, start=start)) == expected


def test_current_week_is_unknown_without_a_state():
    assert current_week(_utc(2026, 9, 6), {}) is None


@pytest.mark.parametrize(("now", "state", "week", "expected"), [
    (_utc(2026, 9, 3), _state(), 1, _utc(2026, 9, 11, 17)),
    (_utc(2026, 12, 23), _state(), 16, _utc(2026, 12, 25, 17)),
    (_utc(2026, 12, 29, 7), _state(start=None), 16, _utc(2026, 12, 25, 17)),
])
def test_week_friday(now, state, week, expected):
    assert schedule.week_friday(now, state, week) == expected


def test_week_one_has_slots_three_days_before_the_start():
    found = slots(_utc(2026, 9, 6, 12), _state(3, "pre"), {1: [_utc(2026, 9, 10, 0, 20)]})

    assert "weekly:2026:w01:2026-09-10T00:20Z" in _names(found, "weekly")


# -- weekly -----------------------------------------------------------------

def test_week_16_has_friday_and_one_slot_per_kickoff():
    found = [s for s in slots(_utc(2026, 12, 23), _state(), {16: _WEEK_16})
             if s.kind == "weekly"]

    assert found[0] == Slot("weekly", "weekly:2026:w16:fri", _utc(2026, 12, 25, 17),
                            _utc(2026, 12, 26, 5), 2026, 16)
    assert [s.name for s in found[1:]] == [
        "weekly:2026:w16:2026-12-25T01:15Z", "weekly:2026:w16:2026-12-25T18:00Z",
        "weekly:2026:w16:2026-12-27T18:00Z", "weekly:2026:w16:2026-12-29T01:15Z"]
    assert [(s.opens, s.closes) for s in found[1:]] == [
        (kickoff - timedelta(hours=1), kickoff) for kickoff in _WEEK_16]


@pytest.mark.parametrize(("last", "friday"), [
    (_utc(2026, 12, 29, 1, 15), _utc(2026, 12, 25, 17)),
    (_utc(2026, 12, 25, 18, 0), _utc(2026, 12, 25, 17)),
    (_utc(2026, 12, 25, 16, 0), _utc(2026, 12, 18, 17)),
], ids=["Tuesday 01:15", "Friday after 17:00", "Friday before 17:00"])
def test_friday_is_the_last_one_before_the_last_kickoff(last, friday):
    found = slots(_utc(2026, 12, 23), _state(), {16: [last]})

    assert next(s for s in found if s.name.endswith(":fri")).opens == friday


def test_the_week_before_is_kept_and_other_weeks_are_not():
    known = {week: [_utc(2026, 12, week, 18)] for week in (14, 15, 16, 17)}

    found = [s for s in slots(_utc(2026, 12, 23), _state(), known) if s.kind == "weekly"]

    assert {s.week for s in found} == {15, 16}


def test_a_week_with_unknown_kickoffs_has_no_slots():
    known = {17: [_utc(2027, 1, 3, 18)], 18: []}

    found = slots(_utc(2027, 1, 6), _state(18), known)

    assert {s.week for s in found if s.kind == "weekly"} == {17}


# -- evening ----------------------------------------------------------------

def test_evenings_cover_the_last_seven_days():
    found = [s for s in slots(_utc(2026, 12, 23, 3), _state(), {}) if s.kind == "evening"]

    assert [s.name for s in found] == [f"evening:2026-12-{day}" for day in range(17, 24)]
    assert found[-1] == Slot("evening", "evening:2026-12-23", _utc(2026, 12, 23, 2),
                             _utc(2026, 12, 23, 11), 2026, 16)


def test_evenings_from_before_the_season_are_left_out():
    """They were never due, so they must not be reported as missed later."""
    found = slots(_utc(2026, 9, 4, 3), _state(3, "pre"), {})

    assert _names(found, "evening") == ["evening:2026-09-02", "evening:2026-09-03",
                                        "evening:2026-09-04"]


def test_evenings_ignore_a_start_date_from_another_season():
    found = slots(_utc(2026, 12, 23, 3), _state(start="2027-09-09"), {})

    assert len(_names(found, "evening")) == 7


@pytest.mark.parametrize("season_type", ["regular", "post"])
def test_no_slots_after_week_18(season_type):
    known = {week: _WEEK_16 for week in range(1, 20)}

    assert slots(_utc(2027, 1, 12, 9), _state(18, season_type), known) == []
