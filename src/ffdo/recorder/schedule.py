"""Works out what is worth recording around a given moment.

Pure: the clock, the NFL state and the kickoff times are all passed in.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

_DAY = timedelta(days=1)
_WEEKS = range(1, 19)
_TUESDAY, _FRIDAY = 1, 4
_WEEK_ONE_LEAD = 8  # days before the season in which week 1 already applies


@dataclass(frozen=True, slots=True)
class Slot:
    """A stretch of time in which something must be recorded, or is lost."""
    kind: str  # "season" | "weekly" | "evening"
    name: str
    opens: datetime
    closes: datetime
    season: int
    week: int | None


def _at(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), timezone.utc)


def recording_day(now: datetime) -> date:
    """The day `now` counts as. It turns at 16:00 UTC, so a US evening stays in one day."""
    return (now - timedelta(hours=16)).date()


def _season_start(state: dict) -> date | None:
    try:
        return date.fromisoformat(state.get("season_start_date") or "")
    except ValueError:
        return None


def _calendar_start(state: dict) -> date | None:
    """This season's start date, or None if the state doesn't have it."""
    start = _season_start(state)
    return start if start is not None and start.year == state.get("season") else None


def _is_near_season(start: date, at: datetime) -> bool:
    return (start - recording_day(at)).days <= _WEEK_ONE_LEAD


def _week_opens(day: date) -> datetime:
    """The Tuesday 08:00 on or before `day`, which is when a new NFL week begins."""
    return _at(day - (day.weekday() - _TUESDAY) % 7 * _DAY, 8)


def current_week(now: datetime, state: dict) -> int | None:
    """The regular-season week, or None outside the regular season.

    It comes from the calendar when the start date is known, because the live
    week can be late or, during an outage, old.
    """
    start = _calendar_start(state)
    if start is not None:
        week = (now - _week_opens(start)) // (7 * _DAY) + 1
        if week < 1 and _is_near_season(start, now):
            return 1
    else:
        week = state.get("week") if state.get("season_type") == "regular" else None
    return week if week in _WEEKS else None


def week_friday(now: datetime, state: dict, week: int) -> datetime:
    """Friday 17:00 of `week`, which must be the current one if there is no start date."""
    start = _calendar_start(state)
    if start is None:
        opens = _week_opens((now - timedelta(hours=8)).date())
    else:
        opens = _week_opens(start) + (week - 1) * 7 * _DAY
    return opens + timedelta(days=3, hours=9)


def slots(now: datetime, state: dict, kickoffs: dict[int, list[datetime]]) -> list[Slot]:
    """Recent, open and coming slots. Closed ones are included so that misses are noticed.

    `state` may be empty; season slots need only the date.
    """
    found = _season_slots(now, state)
    week = current_week(now, state)
    if week is not None:
        for number in (week - 1, week):
            found += _weekly_slots(state["season"], number, kickoffs.get(number) or [])
        found += _evening_slots(now, state, week)
    return found


def _season_slots(now: datetime, state: dict) -> list[Slot]:
    # The state can still describe last season in August, so only the date decides.
    end = _season_start(state)
    if end is None or end.year != now.year:
        end = date(now.year, 9, 15)
    days = [recording_day(now) - back * _DAY for back in range(14, -1, -1)]
    return [Slot("season", f"season:{day}", _at(day, 16), _at(day + _DAY, 16), now.year, None)
            for day in days if date(now.year, 8, 1) <= day < end]


def _weekly_slots(season: int, week: int, kickoffs: list[datetime]) -> list[Slot]:
    if not kickoffs:
        return []
    prefix = f"weekly:{season}:w{week:02d}"
    last = max(kickoffs)
    friday = _at(last.date() - (last.weekday() - _FRIDAY) % 7 * _DAY, 17)
    if friday > last:
        friday -= 7 * _DAY
    return [Slot("weekly", f"{prefix}:fri", friday, friday + timedelta(hours=12), season, week)] + [
        Slot("weekly", f"{prefix}:{kickoff:%Y-%m-%dT%H:%MZ}", kickoff - timedelta(hours=1),
             kickoff, season, week)
        for kickoff in kickoffs
    ]


def _evening_slots(now: datetime, state: dict, week: int) -> list[Slot]:
    start = _calendar_start(state)
    found = []
    for back in range(6, -1, -1):
        day = now.date() - back * _DAY
        slot = Slot("evening", f"evening:{day}", _at(day, 2), _at(day, 11), state["season"], week)
        # Evenings before the season were never due, so they are not misses.
        if start is None or _is_near_season(start, slot.opens):
            found.append(slot)
    return found
