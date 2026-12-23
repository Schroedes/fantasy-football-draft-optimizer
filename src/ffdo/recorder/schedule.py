"""Works out what is worth recording around a given moment.

Pure: the clock, the NFL state and the kickoff times are all passed in.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone

_DAY = timedelta(days=1)
_WEEKS = range(1, 19)
_FRIDAY = 4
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


def _days_until(start: date, now: datetime) -> int:
    return (start - recording_day(now)).days


def current_week(now: datetime, state: dict) -> int | None:
    """The regular-season week, or None outside the regular season."""
    if state.get("season_type") == "regular":
        return state["week"] if state["week"] in _WEEKS else None
    start = _season_start(state)
    if start is not None and 0 <= _days_until(start, now) <= _WEEK_ONE_LEAD:
        return 1
    return None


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
    start = _season_start(state)
    found = []
    for back in range(6, -1, -1):
        day = now.date() - back * _DAY
        slot = Slot("evening", f"evening:{day}", _at(day, 2), _at(day, 11), state["season"], week)
        # An evening that closed before the season was never due, so it is not a miss.
        early = start is not None and _days_until(start, slot.opens) > _WEEK_ONE_LEAD
        if not (early and slot.closes <= now):
            found.append(slot)
    return found
