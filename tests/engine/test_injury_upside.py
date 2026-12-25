from types import SimpleNamespace

import pytest

from ffdo.domain.models import PlayerProfile, PracticeReport, ValuedPlayer
from ffdo.engine import injury_upside

RB_SITS = injury_upside._NOT_YET_ANNOUNCED
RB_SHARE = injury_upside.VACATED_SHARE["RB"][0]


def _world(rows):
    """`rows`: id -> (position, team, this week's points, injury, rest-of-season value)."""
    profiles = {
        pid: PlayerProfile(player_id=pid, first_name=pid, last_name="X", position=pos,
                           team=team, age=25, years_exp=3, injury_status=injury, active=True)
        for pid, (pos, team, _pts, injury, _vor) in rows.items()}
    valued = {pid: ValuedPlayer(profile=profiles[pid], projected_points=0.0, adjusted_points=0.0, vor=vor,
                                tier=1, adjustments={})
              for pid, (*_rest, vor) in rows.items()}
    points = {pid: pts for pid, (_p, _t, pts, _i, _v) in rows.items() if pts is not None}
    return profiles, valued, points


def _run(rows, roster, free, starters, *, slots=("RB",), bench=2, locked=(), reports=None):
    profiles, valued, points = _world(rows)
    league = SimpleNamespace(starting_slots=slots, roster_positions=(*slots, *["BN"] * bench))
    return injury_upside.week_upside(
        free, roster, points, valued, profiles, starters, frozenset(locked), league,
        reports=reports)


STARTER_AND_BACKUP = {
    "starter": ("RB", "SEA", 24.0, "Questionable", 20.0),
    "bench": ("RB", "MIA", 6.0, None, 1.0),
    "worst": ("WR", "NYJ", 5.0, None, -9.0),
    "backup": ("RB", "SEA", 7.0, None, -5.0),
    "other": ("RB", "DAL", 6.5, None, -4.0),
}


def test_the_backup_to_a_questionable_starter_is_worth_adding():
    found = _run(STARTER_AND_BACKUP, ["starter", "bench", "worst"],
                 ["backup", "other"], ["starter"])

    [backup] = found.adds   # `other` would only gain half a point
    assert (backup.player_id, backup.if_sits_id) == ("backup", "starter")
    assert backup.drop_player_id == "worst"
    assert backup.chance == pytest.approx(RB_SITS)
    assert backup.points == pytest.approx(7.0 + RB_SHARE * 24.0)
    assert backup.gain_if_sits == pytest.approx(7.0 + RB_SHARE * 24.0 - 6.0)
    assert backup.expected_gain == pytest.approx(RB_SITS * backup.gain_if_sits)


def test_the_starter_may_be_on_another_team():
    rows = {**STARTER_AND_BACKUP, "bench": ("RB", "MIA", 8.0, None, 1.0)}
    [backup] = _run(rows, ["bench", "worst"], ["backup"], ["bench"], bench=1).adds
    assert backup.if_sits_id == "starter"
    assert backup.gain_if_sits == pytest.approx(7.0 + RB_SHARE * 24.0 - 8.0)


def test_nobody_is_listed_when_everyone_is_healthy():
    rows = {**STARTER_AND_BACKUP, "starter": ("RB", "SEA", 24.0, None, 20.0)}
    found = _run(rows, ["starter", "bench", "worst"], ["backup", "other"], ["starter"])
    assert found.adds == found.holds == ()


def test_a_backup_you_already_have_is_a_hold():
    found = _run(STARTER_AND_BACKUP, ["starter", "worst", "backup"], ["other"], ["starter"])
    assert [(u.player_id, u.if_sits_id) for u in found.holds] == [("backup", "starter")]
    assert found.hold_ids == {"backup"}
    assert found.lineup == {"starter"}


def test_nothing_is_offered_once_the_games_have_started():
    for roster, free in ((["starter", "bench", "worst"], ["backup"]),
                         (["starter", "worst", "backup"], [])):
        found = _run(STARTER_AND_BACKUP, roster, free, ["starter"], locked=["SEA"])
        assert found.adds == found.holds == ()


def test_an_open_spot_needs_no_drop():
    [backup] = _run(STARTER_AND_BACKUP, ["starter", "bench"], ["backup"], ["starter"]).adds
    assert backup.drop_player_id is None


def test_the_drop_is_never_someone_the_lineup_may_need_or_a_star_out_for_a_week():
    rows = {**STARTER_AND_BACKUP,
            "bench": ("RB", "MIA", 6.0, None, -20.0),       # replaces the starter
            "star": ("RB", "DET", None, "Out", -30.0)}      # worth nothing while he is out
    [backup] = _run(rows, ["starter", "bench", "worst", "star"], ["backup"],
                    ["starter"], bench=3).adds
    assert backup.drop_player_id == "worst"

    assert _run(rows, ["starter", "bench", "star"], ["backup"], ["starter"]).adds == ()


def test_a_questionable_pickup_may_sit_too():
    rows = {**STARTER_AND_BACKUP, "backup": ("RB", "SEA", 7.0, "Questionable", -5.0)}
    healthy = _run(STARTER_AND_BACKUP, ["starter", "bench", "worst"], ["backup"], ["starter"])
    hurt = _run(rows, ["starter", "bench", "worst"], ["backup"], ["starter"])
    assert hurt.adds[0].if_sits_id == "starter"
    assert hurt.adds[0].expected_gain == pytest.approx(
        healthy.adds[0].expected_gain * (1 - RB_SITS))


def test_many_questionable_players_are_still_weighed_quickly():
    rows = {f"p{i}": ("WR", f"T{i}", 10.0 + i, "Questionable", 1.0) for i in range(14)}
    rows["worst"] = ("TE", "TX", None, None, -9.0)
    rows["free"] = ("WR", "TY", 9.0, None, 0.0)
    roster = [pid for pid in rows if pid != "free"]
    found = _run(rows, roster, ["free"], ["p13"], slots=("WR",), bench=14)
    assert all(0 < u.chance < 1 for u in found.adds + found.holds)


def test_a_free_agent_who_beats_your_starter_needs_no_injury():
    rows = {"mine": ("TE", "DAL", 18.0, None, 5.0), "worst": ("WR", "NYJ", 5.0, None, -9.0),
            "best": ("TE", "LV", 21.0, None, 0.0), "next": ("TE", "LAC", 20.0, None, 0.0),
            "close": ("TE", "DET", 18.5, None, 0.0)}
    found = _run(rows, ["mine", "worst"], ["next", "best", "close"], ["mine"],
                 slots=("TE",), bench=1)
    [best] = found.adds   # the next best would only start instead of him
    assert (best.player_id, best.drop_player_id, best.if_sits_id) == ("best", "worst", None)
    assert best.gain_if_sits == best.expected_gain == pytest.approx(3.0)
    assert found.checked == 3


def test_a_quarterback_must_fill_a_hole_not_replace_one():
    """In the replay, those who projected higher than the starter added nothing."""
    rows = {"mine": ("QB", "DAL", 18.0, None, 5.0), "worst": ("WR", "NYJ", 5.0, None, -9.0),
            "free": ("QB", "LV", 22.0, None, 0.0)}
    def _adds(rows):
        return [u.player_id for u in _run(
            rows, ["mine", "worst"], ["free"], ["mine"], slots=("QB",), bench=1).adds]
    assert _adds(rows) == []
    assert _adds({**rows, "mine": ("QB", "DAL", None, "Out", 5.0)}) == ["free"]


def test_a_better_defense_replaces_yours():
    rows = {"mine": ("DEF", "CAR", 5.0, None, 5.0), "worst": ("WR", "NYJ", 5.0, None, -9.0),
            "free": ("DEF", "DEN", 9.0, None, 2.0)}
    [free] = _run(rows, ["mine", "worst"], ["free"], ["mine"], slots=("DEF",), bench=1).adds
    assert free.drop_player_id == "mine"


def test_your_starters_free_backup_is_shown_even_if_he_would_not_play():
    rows = {**STARTER_AND_BACKUP, "bench": ("RB", "MIA", 15.5, None, 1.0)}
    found = _run(rows, ["starter", "bench", "worst"], ["backup"], ["starter"])
    assert found.adds == ()
    [backup] = found.backups
    assert (backup.player_id, backup.if_sits_id, backup.behind_id) == (
        "backup", "starter", "bench")
    assert backup.points == pytest.approx(7.0 + RB_SHARE * 24.0)
    assert backup.gain == 0.0


def test_a_backup_worth_adding_is_listed_once():
    found = _run(STARTER_AND_BACKUP, ["starter", "bench", "worst"], ["backup"], ["starter"])
    assert [u.player_id for u in found.adds] == ["backup"]
    assert found.backups == ()


def test_what_your_own_backup_gains_counts_against_a_pickup():
    """`lead` isn't yours, but if he sits your `second` already covers it."""
    rows = {"second": ("RB", "SEA", 9.0, None, 1.0), "lead": ("RB", "SEA", 20.0, "Doubtful", 9.0),
            "worst": ("WR", "NYJ", 5.0, None, -9.0), "free": ("RB", "DAL", 9.5, None, 0.0),
            "other": ("RB", "GB", 5.0, "Questionable", 0.0)}
    assert _run(rows, ["second", "worst"], ["free"], ["second"], bench=1).adds == ()


def test_nobody_worth_more_than_the_pickup_adds_is_dropped():
    def _adds(value):
        rows = {**STARTER_AND_BACKUP, "worst": ("WR", "NYJ", 5.0, None, value)}
        found = _run(rows, ["starter", "bench", "worst"], ["backup"], ["starter"])
        return [u.player_id for u in found.adds], [b.player_id for b in found.backups]

    assert _adds(0.5) == (["backup"], [])
    assert _adds(200.0) == ([], ["backup"])   # still shown, as not worth it


@pytest.mark.parametrize("position, status, report, expected", [
    ("RB", None, None, None),
    ("RB", "Out", None, None),
    ("DEF", "Questionable", None, None),
    ("RB", "Doubtful", None, 0.98),
    ("RB", "Questionable", None, 0.22),
    ("QB", "Questionable", PracticeReport("limited", None), 0.22),
    ("QB", "Questionable", PracticeReport("full", None), 0.14),
    ("WR", "Questionable", PracticeReport("none", None), 0.22),      # maybe a rest day
    ("WR", "Questionable", PracticeReport("none", "Questionable"), 0.45),
    ("TE", "Questionable", PracticeReport("full", "Questionable"), 0.07),
    ("QB", "Questionable", PracticeReport(None, "Questionable"), 0.47),
    ("RB", "Questionable", PracticeReport("none", "Doubtful"), 0.98),
    ("RB", "Questionable", PracticeReport("full", "Out"), 0.98),
])
def test_the_chance_of_sitting_follows_the_practice_report(position, status, report, expected):
    profile = PlayerProfile("p", "P", "X", position, "SEA", 25, 3, status, True)
    assert injury_upside.sit_chance(profile, report) == expected


def test_reports_reach_the_players_they_are_about():
    found = _run(STARTER_AND_BACKUP, ["starter", "bench", "worst"], ["backup"], ["starter"],
                 reports={"starter": PracticeReport("none", "Questionable")})
    assert found.adds[0].chance == pytest.approx(0.45)


def test_a_pickup_must_add_a_point_on_average():
    rows = {**STARTER_AND_BACKUP, "bench": ("RB", "MIA", 11.0, None, 1.0)}
    found = _run(rows, ["starter", "bench", "worst"], ["backup"], ["starter"])
    assert found.adds == ()   # 3.9 points at 22%
    assert [b.player_id for b in found.backups] == ["backup"]


def test_the_free_backup_to_a_questionable_bench_player_is_shown_if_he_would_play():
    rows = {"star": ("RB", "ATL", 16.0, None, 9.0), "starter": ("RB", "SEA", 11.0, "Questionable", 3.0),
            "third": ("RB", "MIA", 10.0, "Questionable", 1.0), "top": ("RB", "DET", 12.0, "Questionable", 5.0),
            "backup": ("RB", "SEA", 9.0, None, -5.0)}
    found = _run(rows, ["star", "top", "starter", "third"], ["backup"], ["star", "top"],
                 slots=("RB", "RB"))
    assert found.backups == ()   # with only `starter` out, he wouldn't play


def test_a_teammate_is_raised_until_the_feed_catches_up():
    rows = {"out": ("RB", "SEA", None, "Out", 0.0), "next": ("RB", "SEA", 7.5, None, 0.0),
            "third": ("RB", "SEA", 1.0, None, 0.0), "other": ("RB", "DAL", 7.0, None, 0.0)}
    profiles, _valued, points = _world(rows)
    last_week = {"out": 13.5, "next": 5.5, "third": 1.0, "other": 6.0}

    raised, because = injury_upside.after_ruled_out(points, last_week, profiles)
    assert raised["next"] == pytest.approx(5.5 + RB_SHARE * 13.5)
    assert raised["other"] == 7.0
    assert because == {"next": "out", "third": "out"}

    caught_up = {**points, "next": 9.0, "third": 4.0}
    assert injury_upside.after_ruled_out(caught_up, last_week, profiles) == (caught_up, {})
    # Out since before last week: nothing left to price in.
    del last_week["out"]
    assert injury_upside.after_ruled_out(points, last_week, profiles) == (points, {})


def test_a_teammate_is_not_raised_above_the_player_who_is_out():
    """Two quarterbacks shared the week before; one can't get both shares."""
    rows = {"out": ("QB", "NYJ", None, "Out", 0.0), "next": ("QB", "NYJ", 9.0, None, 0.0)}
    profiles, _valued, points = _world(rows)
    raised, _because = injury_upside.after_ruled_out(points, {"out": 11.0, "next": 8.0}, profiles)
    assert raised["next"] == 11.0   # not 8.0 + 0.78 * 11.0
    # Already the better of the two: nothing to add.
    points["next"] = 12.0
    assert injury_upside.after_ruled_out(
        points, {"out": 11.0, "next": 12.0}, profiles) == (points, {})


def test_a_quarterback_who_already_has_the_job_leaves_nothing_for_the_next():
    rows = {"out": ("QB", "PHI", None, "Out", 0.0), "third": ("QB", "PHI", 0.0, None, 0.0),
            "starts": ("QB", "PHI", 11.4, None, 0.0)}
    profiles, _valued, points = _world(rows)
    # `starts` had no projection last week.
    assert injury_upside.after_ruled_out(
        points, {"out": 11.0, "third": 0.0}, profiles) == (points, {})
