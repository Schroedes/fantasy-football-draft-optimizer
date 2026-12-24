from ffdo.domain.models import PlayerProfile, SlotDiff, WeeklyProjection
from ffdo.engine import weekly_lineup

# Match the League fixture shape used in tests/engine/test_ros_value.py --
# a minimal object with `.scoring_settings` and `.starting_slots`.
# (Copy that exact helper/class here rather than importing across test
# files, matching this codebase's existing tests/engine/ convention of
# each test file owning its own fixtures.)


def _value(player_ids, league, *, weekly_points, profiles, bye_teams):
    points = weekly_lineup.playable_points(
        player_ids, league, weekly_points=weekly_points, profiles=profiles, bye_teams=bye_teams)
    return weekly_lineup.weekly_value(player_ids, league, points=points, profiles=profiles)


def _profile(pid, position, team="AAA", injury_status=None, active=True):
    return PlayerProfile(
        player_id=pid, first_name=pid, last_name="X", position=position,
        team=team, age=25, years_exp=3, injury_status=injury_status,
        active=active,
    )


def _proj(pid, week, **stats):
    return WeeklyProjection(player_id=pid, season=2026, week=week, stats=stats)


SCORING = {"pass_yd": 0.04, "pass_td": 4.0, "rush_yd": 0.1, "rush_td": 6.0,
          "rec": 1.0, "rec_yd": 0.1, "rec_td": 6.0}


class _League:
    def __init__(self, starting_slots, scoring_settings=SCORING, num_teams=2):
        self.starting_slots = starting_slots
        self.scoring_settings = scoring_settings
        self.num_teams = num_teams


def test_weekly_value_excludes_a_bye_team_player_entirely():
    profiles = {"p1": _profile("p1", "RB", team="BYE")}
    weekly_points = {"p1": _proj("p1", 10, rush_yd=100.0, rush_td=1.0)}
    league = _League(starting_slots=("RB",))

    valued = _value(
        ["p1"], league, weekly_points=weekly_points, profiles=profiles,
        bye_teams=frozenset({"BYE"}))
    assert "p1" not in valued


def test_weekly_value_excludes_a_hard_out_player_entirely():
    profiles = {"p1": _profile("p1", "RB", injury_status="Out")}
    weekly_points = {"p1": _proj("p1", 10, rush_yd=100.0, rush_td=1.0)}
    league = _League(starting_slots=("RB",))

    valued = _value(
        ["p1"], league, weekly_points=weekly_points, profiles=profiles,
        bye_teams=frozenset())
    assert "p1" not in valued


def test_weekly_value_includes_a_merely_questionable_player():
    profiles = {"p1": _profile("p1", "RB", injury_status="Questionable")}
    weekly_points = {"p1": _proj("p1", 10, rush_yd=100.0, rush_td=1.0)}
    league = _League(starting_slots=("RB",))

    valued = _value(
        ["p1"], league, weekly_points=weekly_points, profiles=profiles,
        bye_teams=frozenset())
    assert "p1" in valued


def test_optimal_slots_assigns_dedicated_slots_by_rank():
    profiles = {"p_hi": _profile("p_hi", "RB"), "p_lo": _profile("p_lo", "RB")}
    weekly_points = {"p_hi": _proj("p_hi", 10, rush_yd=150.0),
                     "p_lo": _proj("p_lo", 10, rush_yd=20.0)}
    league = _League(starting_slots=("RB",))

    valued = _value(
        ["p_hi", "p_lo"], league, weekly_points=weekly_points,
        profiles=profiles, bye_teams=frozenset())
    slots = weekly_lineup.optimal_slots(valued, league)
    assert slots == {0: "p_hi"}


def test_optimal_slots_flex_takes_the_best_remaining_eligible_player():
    profiles = {"p_rb1": _profile("p_rb1", "RB"), "p_rb2": _profile("p_rb2", "RB"),
               "p_rb3": _profile("p_rb3", "RB"), "p_wr1": _profile("p_wr1", "WR")}
    weekly_points = {
        "p_rb1": _proj("p_rb1", 10, rush_yd=150.0),   # best RB -> dedicated RB slot
        "p_rb2": _proj("p_rb2", 10, rush_yd=60.0),    # 2nd RB -> should win FLEX over p_wr1
        "p_rb3": _proj("p_rb3", 10, rush_yd=5.0),     # weak filler -- must not win anything
        "p_wr1": _proj("p_wr1", 10, rec=3.0, rec_yd=20.0),   # projects 5.0, below p_rb2's 6.0
    }
    league = _League(starting_slots=("RB", "FLEX"))

    valued = _value(
        ["p_rb1", "p_rb2", "p_rb3", "p_wr1"], league, weekly_points=weekly_points,
        profiles=profiles, bye_teams=frozenset())
    slots = weekly_lineup.optimal_slots(valued, league)
    assert slots[0] == "p_rb1"
    assert slots[1] == "p_rb2"


def test_optimal_slots_processes_dedicated_slots_before_flex_regardless_of_roster_order():
    """The critical ordering case: FLEX appears BEFORE the dedicated RB slot
    in `starting_slots`. `engine.replacement.greedy_fill_slots` always fills
    ALL dedicated slots first, then FLEX -- `optimal_slots` must reproduce
    that two-phase order, not a naive left-to-right walk of
    `starting_slots`, or FLEX could steal the best RB before the dedicated
    RB slot gets a turn."""
    profiles = {"p_rb1": _profile("p_rb1", "RB"), "p_rb2": _profile("p_rb2", "RB")}
    weekly_points = {"p_rb1": _proj("p_rb1", 10, rush_yd=150.0),
                     "p_rb2": _proj("p_rb2", 10, rush_yd=60.0)}
    league = _League(starting_slots=("FLEX", "RB"))   # FLEX listed FIRST

    valued = _value(
        ["p_rb1", "p_rb2"], league, weekly_points=weekly_points,
        profiles=profiles, bye_teams=frozenset())
    slots = weekly_lineup.optimal_slots(valued, league)
    # Dedicated RB slot (index 1) must get the BEST RB (p_rb1), even though
    # FLEX (index 0) is processed... wait, is listed first in the tuple.
    # A naive left-to-right walk would let FLEX (index 0) grab p_rb1 first.
    # The correct two-phase algorithm fills the dedicated RB slot (index 1)
    # with p_rb1 and leaves FLEX (index 0) with the remaining p_rb2.
    assert slots[1] == "p_rb1"
    assert slots[0] == "p_rb2"


def test_optimal_slots_none_when_fewer_eligible_players_than_slots():
    profiles = {"p1": _profile("p1", "RB")}
    weekly_points = {"p1": _proj("p1", 10, rush_yd=100.0)}
    league = _League(starting_slots=("RB", "RB"))

    valued = _value(
        ["p1"], league, weekly_points=weekly_points, profiles=profiles,
        bye_teams=frozenset())
    slots = weekly_lineup.optimal_slots(valued, league)
    assert slots[0] == "p1"
    assert slots[1] is None


def _valued_from(profiles, weekly_points, league, bye_teams=frozenset()):
    return _value(
        list(profiles), league, weekly_points=weekly_points, profiles=profiles,
        bye_teams=bye_teams)


def test_diff_match_when_current_equals_optimal():
    profiles = {"p1": _profile("p1", "RB")}
    weekly_points = {"p1": _proj("p1", 10, rush_yd=100.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)

    rows = weekly_lineup.diff(("p1",), optimal, frozenset(), valued, profiles, league)
    assert rows == [SlotDiff(slot_index=0, slot_label="RB", status="match",
                             current_player_id="p1", optimal_player_id=None, delta=0.0)]


def test_diff_suggested_swap_when_better_option_is_unlocked():
    profiles = {"p_bench": _profile("p_bench", "RB", team="BENCH_TEAM"),
               "p_started": _profile("p_started", "RB", team="STARTED_TEAM")}
    weekly_points = {"p_bench": _proj("p_bench", 10, rush_yd=150.0),
                     "p_started": _proj("p_started", 10, rush_yd=20.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)
    assert optimal[0] == "p_bench"

    rows = weekly_lineup.diff(("p_started",), optimal, frozenset(),
                              valued, profiles, league)
    row = rows[0]
    assert row.status == "suggested_swap"
    assert row.current_player_id == "p_started"
    assert row.optimal_player_id == "p_bench"
    assert row.delta > 0


def test_diff_missed_when_current_starters_team_already_locked():
    profiles = {"p_bench": _profile("p_bench", "RB", team="BENCH_TEAM"),
               "p_started": _profile("p_started", "RB", team="STARTED_TEAM")}
    weekly_points = {"p_bench": _proj("p_bench", 10, rush_yd=150.0),
                     "p_started": _proj("p_started", 10, rush_yd=20.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)

    rows = weekly_lineup.diff(("p_started",), optimal, frozenset({"STARTED_TEAM"}),
                              valued, profiles, league)
    assert rows[0].status == "missed"


def test_diff_missed_for_an_empty_slot_whose_only_fix_already_locked():
    profiles = {"p_bench": _profile("p_bench", "RB", team="BENCH_TEAM"),
               "p_filler": _profile("p_filler", "RB", team="FILLER_TEAM")}
    weekly_points = {"p_bench": _proj("p_bench", 10, rush_yd=150.0),
                     "p_filler": _proj("p_filler", 10, rush_yd=5.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)
    assert optimal[0] == "p_bench"

    rows = weekly_lineup.diff((None,), optimal, frozenset({"BENCH_TEAM"}),
                              valued, profiles, league)
    assert rows[0].status == "missed"
    assert rows[0].current_player_id is None
    assert rows[0].optimal_player_id == "p_bench"


def test_diff_suggested_swap_for_an_empty_slot_whose_fix_is_still_unlocked():
    profiles = {"p_bench": _profile("p_bench", "RB", team="BENCH_TEAM"),
               "p_filler": _profile("p_filler", "RB", team="FILLER_TEAM")}
    weekly_points = {"p_bench": _proj("p_bench", 10, rush_yd=150.0),
                     "p_filler": _proj("p_filler", 10, rush_yd=5.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)

    rows = weekly_lineup.diff((None,), optimal, frozenset(),
                              valued, profiles, league)
    assert rows[0].status == "suggested_swap"


def test_diff_match_when_both_current_and_optimal_are_empty():
    league = _League(starting_slots=("RB",))
    rows = weekly_lineup.diff((None,), {0: None}, frozenset(), {}, {}, league)
    assert rows[0].status == "match"
    assert rows[0].current_player_id is None
    assert rows[0].optimal_player_id is None


def test_diff_current_starter_excluded_from_valued_still_shows_a_zero_value():
    """A current starter who was excluded from `valued` (bye/hard-out) must
    not crash the diff, and reads as 0.0 rather than raising KeyError."""
    profiles = {"p_bye": _profile("p_bye", "RB", team="BYE_TEAM"),
               "p_bench": _profile("p_bench", "RB", team="BENCH_TEAM"),
               "p_filler": _profile("p_filler", "RB", team="FILLER_TEAM")}
    weekly_points = {"p_bye": _proj("p_bye", 10, rush_yd=150.0),
                     "p_bench": _proj("p_bench", 10, rush_yd=50.0),
                     "p_filler": _proj("p_filler", 10, rush_yd=5.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league, bye_teams=frozenset({"BYE_TEAM"}))
    assert "p_bye" not in valued
    optimal = weekly_lineup.optimal_slots(valued, league)
    assert optimal[0] == "p_bench"

    rows = weekly_lineup.diff(("p_bye",), optimal, frozenset(), valued, profiles, league)
    assert rows[0].current_player_id == "p_bye"
    assert rows[0].status == "suggested_swap"
    assert rows[0].delta == 5.0   # all of p_bench's projection


def test_diff_match_for_permutation_equivalent_lineup_not_offsetting_swaps():
    """Two RBs with IDENTICAL weekly points can be
    slotted either way between the dedicated RB slot and FLEX with no
    change to total value. `optimal_slots` picks one specific arrangement
    (by its internal tie-break); if the user's actual lineup happens to
    have them the other way around, the diff must NOT report two
    offsetting "suggested_swap" rows (one recommending a change that is
    strictly worse) -- both slots are already optimal in aggregate, so
    both must read "match".
    """
    profiles = {"p_rb_a": _profile("p_rb_a", "RB"), "p_rb_b": _profile("p_rb_b", "RB")}
    weekly_points = {"p_rb_a": _proj("p_rb_a", 10, rush_yd=100.0),
                     "p_rb_b": _proj("p_rb_b", 10, rush_yd=100.0)}
    league = _League(starting_slots=("RB", "FLEX"))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)
    assert optimal == {0: "p_rb_b", 1: "p_rb_a"}

    # Current lineup has the pair in the REVERSE arrangement from `optimal`.
    rows = weekly_lineup.diff(("p_rb_a", "p_rb_b"), optimal, frozenset(),
                              valued, profiles, league)
    assert rows[0].status == "match"
    assert rows[1].status == "match"


def test_diff_never_suggests_bringing_in_a_player_already_starting_elsewhere():
    """`optimal_slots` can list a current starter in a different slot (here
    p_rb_mid moves from RB to FLEX once p_rb_hi claims RB). He isn't on the
    bench, so he must never be the player to "bring in", nor the one to sit:
    the WR in FLEX is the only starter who doesn't belong.
    """
    profiles = {"p_rb_hi": _profile("p_rb_hi", "RB"), "p_rb_mid": _profile("p_rb_mid", "RB"),
               "p_rb_lo": _profile("p_rb_lo", "RB"), "p_wr": _profile("p_wr", "WR")}
    weekly_points = {
        "p_rb_hi": _proj("p_rb_hi", 10, rush_yd=150.0),
        "p_rb_mid": _proj("p_rb_mid", 10, rush_yd=60.0),
        "p_rb_lo": _proj("p_rb_lo", 10, rush_yd=5.0),
        "p_wr": _proj("p_wr", 10, rec=3.0, rec_yd=20.0),
    }
    league = _League(starting_slots=("RB", "FLEX"))
    valued = _valued_from(profiles, weekly_points, league)
    optimal = weekly_lineup.optimal_slots(valued, league)
    assert optimal == {0: "p_rb_hi", 1: "p_rb_mid"}

    # Current lineup: p_rb_mid started at RB (not yet swapped for p_rb_hi),
    # a WR in FLEX, p_rb_hi still on the bench.
    rows = weekly_lineup.diff(("p_rb_mid", "p_wr"), optimal, frozenset(),
                              valued, profiles, league)

    rb_row, flex_row = rows
    assert rb_row.status == "match"
    assert rb_row.current_player_id == "p_rb_mid"
    assert rb_row.optimal_player_id is None

    assert flex_row.status == "suggested_swap"
    assert flex_row.current_player_id == "p_wr"
    assert flex_row.optimal_player_id == "p_rb_hi"
    assert flex_row.delta == 10.0


def test_diff_match_when_no_eligible_replacement_exists_at_all():
    """A bye-week starter with NO bench replacement league-wide at that
    position (`optimal.get(i)` is `None`) must read as "match", not a
    "suggested_swap" to a blank optimal player."""
    profiles = {"p_bye": _profile("p_bye", "RB", team="BYE_TEAM")}
    weekly_points = {"p_bye": _proj("p_bye", 10, rush_yd=150.0)}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, weekly_points, league, bye_teams=frozenset({"BYE_TEAM"}))
    assert valued == {}
    optimal = weekly_lineup.optimal_slots(valued, league)
    assert optimal[0] is None

    rows = weekly_lineup.diff(("p_bye",), optimal, frozenset(), valued, profiles, league)
    assert rows[0].status == "match"
    assert rows[0].current_player_id == "p_bye"
    assert rows[0].optimal_player_id is None


def _superflex_case():
    """A superflex team choosing between a second QB and a WR.

    p_qb2 projects 18.0 and p_wr2 14.0, so p_qb2 scores more. But QBs are
    deep here (the replacement QB projects 17.0) and WRs are shallow (the
    replacement WR projects 2.0), so p_wr2 has far more value over
    replacement: 12.0 against 1.0. In a lineup only the points count.
    """
    points = {"p_qb1": 20.0, "p_qb2": 18.0, "o_qb1": 19.0, "o_qb2": 17.5, "o_qb3": 17.0,
              "p_wr1": 16.0, "p_wr2": 14.0, "o_wr1": 2.0}
    profiles = {pid: _profile(pid, pid[2:4].upper()) for pid in points}
    weekly_points = {
        pid: (_proj(pid, 10, pass_yd=pts * 25) if "qb" in pid else _proj(pid, 10, rec_yd=pts * 10))
        for pid, pts in points.items()}
    league = _League(starting_slots=("QB", "WR", "SUPER_FLEX"))
    valued = _valued_from(profiles, weekly_points, league)
    mine = {pid: vp for pid, vp in valued.items() if pid.startswith("p_")}
    assert valued["p_wr2"].vor > valued["p_qb2"].vor   # the trap is real
    return profiles, league, valued, mine


def test_optimal_slots_superflex_takes_the_higher_projection_not_the_higher_vor():
    _profiles, league, _valued, mine = _superflex_case()
    assert weekly_lineup.optimal_slots(mine, league) == {0: "p_qb1", 1: "p_wr1", 2: "p_qb2"}


def test_optimal_slots_flex_takes_the_higher_projection_not_the_higher_vor():
    """Same trap in a one-QB league: the WR projects 1 point more, the TE
    has more value over a weak replacement TE."""
    points = {"p_wr": 11.0, "p_te": 10.0, "o_wr": 9.9, "o_te": 1.0}
    profiles = {pid: _profile(pid, pid[2:4].upper()) for pid in points}
    weekly_points = {pid: _proj(pid, 10, rec_yd=p * 10) for pid, p in points.items()}
    league = _League(starting_slots=("FLEX",))
    valued = _valued_from(profiles, weekly_points, league)
    assert valued["p_te"].vor > valued["p_wr"].vor
    mine = {pid: valued[pid] for pid in ("p_wr", "p_te")}
    assert weekly_lineup.optimal_slots(mine, league) == {0: "p_wr"}


def test_optimal_slots_fills_flex_before_superflex_whatever_order_the_league_lists_them():
    """If SUPER_FLEX went first it would take the WR (15 over the QB's 14)
    and leave FLEX with a 3-point RB. FLEX can't use the QB, so it must
    choose first."""
    points = {"p_qb": 14.0, "p_wr": 15.0, "p_rb": 3.0}
    profiles = {pid: _profile(pid, pid[2:4].upper()) for pid in points}
    weekly_points = {
        "p_qb": _proj("p_qb", 10, pass_yd=350.0),
        "p_wr": _proj("p_wr", 10, rec_yd=150.0),
        "p_rb": _proj("p_rb", 10, rush_yd=30.0)}
    league = _League(starting_slots=("SUPER_FLEX", "FLEX"))
    valued = _valued_from(profiles, weekly_points, league)
    assert weekly_lineup.optimal_slots(valued, league) == {0: "p_qb", 1: "p_wr"}


def test_diff_suggests_the_higher_projection_even_when_its_vor_is_lower():
    profiles, league, valued, mine = _superflex_case()
    optimal = weekly_lineup.optimal_slots(mine, league)
    rows = weekly_lineup.diff(("p_qb1", "p_wr1", "p_wr2"), optimal, frozenset(),
                              valued, profiles, league)
    assert [r.status for r in rows] == ["match", "match", "suggested_swap"]
    assert rows[2].optimal_player_id == "p_qb2"
    assert rows[2].delta == 4.0   # projected points gained, 18.0 - 14.0


def test_diff_fills_an_empty_slot_with_a_replacement_level_player():
    """His value over replacement is 0.0, but he still scores more than nobody."""
    profiles = {"p_rb": _profile("p_rb", "RB")}
    league = _League(starting_slots=("RB",))
    valued = _valued_from(profiles, {"p_rb": _proj("p_rb", 10, rush_yd=80.0)}, league)
    assert valued["p_rb"].vor == 0.0
    rows = weekly_lineup.diff((None,), {0: "p_rb"}, frozenset(), valued, profiles, league)
    assert rows[0].status == "suggested_swap"
    assert rows[0].delta == 8.0


def _swaps(slots, points, current, locked=()):
    """Diff rows that aren't "match", as (slot, status, out, in, gain)."""
    return [(r.slot_label, r.status, r.current_player_id, r.optimal_player_id, r.delta)
            for r in _diff_rows(slots, points, current, locked) if r.status != "match"]


def _diff_rows(slots, points, current, locked=()):
    """Player ids start with their position ("wr_a"); each plays for a team
    named after himself, so `locked` is a list of player ids.
    """
    profiles = {pid: _profile(pid, pid.split("_")[0].upper(), team=pid) for pid in points}
    weekly_points = {pid: _proj(pid, 10, rec_yd=p * 10) for pid, p in points.items()}
    league = _League(starting_slots=slots)
    valued = _valued_from(profiles, weekly_points, league)
    rows = weekly_lineup.diff(current, weekly_lineup.optimal_slots(valued, league),
                              frozenset(locked), valued, profiles, league)
    assert [r.current_player_id for r in rows] == list(current)
    return rows


def test_diff_finds_an_upgrade_when_the_best_starter_sits_in_flex():
    """The best lineup lists wr_a at WR and wr_c at FLEX, but wr_a can stay
    in FLEX: the only real change is wr_c in for wr_b."""
    points = {"wr_a": 15.0, "wr_b": 10.0, "wr_c": 12.0}
    assert _swaps(("WR", "FLEX"), points, ("wr_b", "wr_a")) == [
        ("WR", "suggested_swap", "wr_b", "wr_c", 2.0)]


def test_diff_finds_an_upgrade_when_the_best_starter_sits_in_superflex():
    points = {"qb_a": 20.0, "qb_b": 14.0, "qb_c": 17.0, "wr_a": 11.0}
    assert _swaps(("QB", "WR", "SUPER_FLEX"), points, ("qb_b", "wr_a", "qb_a")) == [
        ("QB", "suggested_swap", "qb_b", "qb_c", 3.0)]


def test_diff_reports_an_upgrade_that_only_fits_if_a_starter_moves():
    """qb_b can only play SUPER_FLEX, so wr_a has to move to WR and wr_b is
    the one benched. The gain is the whole reshuffle's: 12 - 10, not 12 - 15."""
    points = {"qb_a": 20.0, "qb_b": 12.0, "wr_a": 15.0, "wr_b": 10.0}
    assert _swaps(("QB", "WR", "SUPER_FLEX"), points, ("qb_a", "wr_b", "wr_a")) == [
        ("SUPER_FLEX", "suggested_swap", "wr_a", "qb_b", 2.0)]


def test_diff_reports_a_reshuffle_as_missed_when_the_starter_who_must_move_is_locked():
    points = {"qb_a": 20.0, "qb_b": 12.0, "wr_a": 15.0, "wr_b": 10.0}
    assert _swaps(("QB", "WR", "SUPER_FLEX"), points, ("qb_a", "wr_b", "wr_a"),
                  locked=["wr_a"]) == [("WR", "missed", "wr_b", "qb_b", 2.0)]


def test_diff_still_suggests_a_direct_swap_around_a_locked_starter():
    points = {"wr_a": 15.0, "wr_b": 10.0, "wr_c": 12.0}
    assert _swaps(("WR", "FLEX"), points, ("wr_b", "wr_a"), locked=["wr_a"]) == [
        ("WR", "suggested_swap", "wr_b", "wr_c", 2.0)]


def test_diff_never_suggests_a_bench_player_whose_game_has_started():
    points = {"wr_a": 15.0, "wr_b": 10.0}
    assert _swaps(("WR",), points, ("wr_b",), locked=["wr_a"]) == [
        ("WR", "missed", "wr_b", "wr_a", 5.0)]


def test_diff_pairs_each_incoming_player_with_a_different_benched_one():
    points = {"wr_a": 15.0, "wr_b": 9.0, "wr_c": 4.0, "wr_d": 13.0, "wr_e": 10.0}
    swaps = _swaps(("WR", "WR", "FLEX"), points, ("wr_b", "wr_c", "wr_a"))
    assert sum(gain for *_, gain in swaps) == 10.0
    assert {(out, new) for _, _, out, new, _ in swaps} == {("wr_c", "wr_d"), ("wr_b", "wr_e")}


def test_diff_credits_each_gain_to_the_row_it_belongs_to():
    points = {"qb_a": 18.0, "qb_b": 13.0, "wr_a": 17.0, "te_a": 1.0}
    assert _swaps(("SUPER_FLEX", "QB"), points, ("te_a", "qb_b")) == [
        ("SUPER_FLEX", "suggested_swap", "te_a", "wr_a", 16.0),
        ("QB", "suggested_swap", "qb_b", "qb_a", 5.0)]


def test_diff_fills_two_empty_slots_when_only_one_order_fits_both():
    points = {"qb_a": 20.0, "te_a": 9.0}
    assert _swaps(("SUPER_FLEX", "QB"), points, (None, None)) == [
        ("SUPER_FLEX", "suggested_swap", None, "te_a", 9.0),
        ("QB", "suggested_swap", None, "qb_a", 20.0)]


def test_suggested_lineup_is_the_current_one_with_only_the_suggested_swaps_made():
    rows = [SlotDiff(0, "QB", "match", "qb_a", None, 0.0),
            SlotDiff(1, "WR", "suggested_swap", "wr_b", "wr_c", 2.0),
            SlotDiff(2, "RB", "missed", "rb_b", "rb_a", 4.0),   # too late to advise
            SlotDiff(3, "FLEX", "match", None, None, 0.0)]
    assert weekly_lineup.suggested_lineup(rows) == {0: "qb_a", 1: "wr_c", 2: "rb_b", 3: None}


_MOVE_CASE = (("QB", "WR", "SUPER_FLEX"),
              {"qb_a": 20.0, "qb_b": 12.0, "wr_a": 15.0, "wr_b": 10.0},
              ("qb_a", "wr_b", "wr_a"))


def test_diff_says_which_starter_moves_and_who_sits():
    """Only putting qb_b in for wr_a would lose 3 points. The 2-point gain
    needs wr_a at WR and wr_b on the bench, so the row has to say so."""
    row = _diff_rows(*_MOVE_CASE)[2]
    assert row.optimal_player_id == "qb_b"
    assert row.moves == (("wr_a", 1),)   # to slot 1, WR
    assert row.benched_player_id == "wr_b"


def test_diff_direct_swap_has_no_moves_and_benches_the_player_in_that_slot():
    row = _diff_rows(("WR",), {"wr_a": 15.0, "wr_b": 10.0}, ("wr_b",))[0]
    assert row.moves == ()
    assert row.benched_player_id == "wr_b"


def test_diff_move_into_an_empty_slot_benches_nobody():
    row = _diff_rows(("QB", "WR", "SUPER_FLEX"), {"qb_a": 20.0, "qb_b": 12.0, "wr_a": 15.0},
                     ("qb_a", None, "wr_a"))[2]
    assert (row.optimal_player_id, row.moves, row.benched_player_id, row.delta) == (
        "qb_b", (("wr_a", 1),), None, 12.0)


def test_suggested_lineup_makes_the_moves_too():
    assert weekly_lineup.suggested_lineup(_diff_rows(*_MOVE_CASE)) == {
        0: "qb_a", 1: "wr_a", 2: "qb_b"}


def _changes(slots, points, current, started=(), out=()):
    """`best_changes` rows and the `scratches` in them. Ids work as in
    `_diff_rows`; `started` players' games have begun and `out` ones can't play."""
    profiles = {pid: _profile(pid, pid.split("_")[0].upper(), team=pid,
                              injury_status="Out" if pid in out else None)
                for pid in points}
    weekly_points = {pid: _proj(pid, 10, rec_yd=p * 10) for pid, p in points.items()}
    league = _League(starting_slots=slots)
    valued = _value(points, league, weekly_points=weekly_points,
                                        profiles=profiles, bye_teams=frozenset())
    rows = weekly_lineup.best_changes(current, valued, frozenset(started), profiles, league)
    assert [r.slot_index for r in rows] == list(range(len(slots)))
    return rows, weekly_lineup.scratches(rows, current, frozenset(started), profiles)


def test_weekly_value_excludes_a_player_away_from_his_team():
    profiles = {"p1": _profile("p1", "WR", injury_status="NA")}
    valued = _value(
        ["p1"], _League(starting_slots=("WR",)),
        weekly_points={"p1": _proj("p1", 10, rec_yd=100.0)}, profiles=profiles,
        bye_teams=frozenset())
    assert valued == {}


def test_scratch_names_the_best_replacement():
    points = {"rb_a": 15.0, "rb_b": 6.0, "rb_c": 9.0}
    _, found = _changes(("RB",), points, ("rb_a",), out=["rb_a"])
    assert [(s.player_id, s.slot_label, s.replacement_id, s.moves) for s in found] == [
        ("rb_a", "RB", "rb_c", ())]


def test_scratch_passes_over_a_bench_player_who_has_already_played():
    points = {"rb_a": 15.0, "rb_b": 6.0, "rb_c": 9.0}
    rows, found = _changes(("RB",), points, ("rb_a",), started=["rb_c"], out=["rb_a"])
    assert [s.replacement_id for s in found] == ["rb_b"]
    assert [(r.status, r.optimal_player_id) for r in rows] == [("suggested_swap", "rb_b")]


def test_scratch_finds_a_replacement_when_a_better_one_is_shut_out_by_a_started_starter():
    """wr_a would be the better FLEX, but rb_b's game has started and he is in it."""
    points = {"rb_a": 15.0, "rb_b": 3.0, "rb_c": 2.0, "wr_a": 9.0}
    _, found = _changes(("RB", "FLEX"), points, ("rb_a", "rb_b"),
                        started=["rb_b"], out=["rb_a"])
    assert [s.replacement_id for s in found] == ["rb_c"]


def test_scratch_lists_the_starter_who_must_change_slots():
    points = {"rb_a": 15.0, "wr_a": 12.0, "wr_b": 8.0, "rb_b": 10.0}
    _, found = _changes(("RB", "WR", "FLEX"), points, ("rb_a", "wr_a", "rb_b"), out=["rb_a"])
    assert [(s.replacement_id, s.moves) for s in found] == [("wr_b", (("rb_b", 0),))]


def test_scratch_without_anyone_to_replace_him_still_counts():
    points = {"qb_a": 20.0, "rb_a": 9.0}
    _, found = _changes(("QB",), points, ("qb_a",), out=["qb_a"])
    assert [(s.player_id, s.replacement_id) for s in found] == [("qb_a", None)]


def test_no_scratch_for_a_healthy_starter_a_benched_player_or_a_started_game():
    points = {"rb_a": 15.0, "rb_b": 6.0, "wr_a": 9.0, "wr_b": 5.0}
    _, found = _changes(("RB", "WR"), points, ("rb_a", "wr_a"),
                        started=["wr_a"], out=["rb_b", "wr_a"])
    assert found == []


def test_two_scratches_get_different_replacements():
    points = {"rb_a": 15.0, "rb_b": 14.0, "rb_c": 6.0, "rb_d": 9.0}
    _, found = _changes(("RB", "RB"), points, ("rb_a", "rb_b"), out=["rb_a", "rb_b"])
    assert {s.replacement_id for s in found} == {"rb_c", "rb_d"}


def test_best_changes_still_reports_what_is_too_late_to_fix():
    points = {"rb_a": 5.0, "rb_b": 15.0, "wr_a": 8.0, "wr_b": 11.0}
    rows, _ = _changes(("RB", "WR"), points, ("rb_a", "wr_a"), started=["rb_a"])
    assert [(r.status, r.optimal_player_id, r.delta) for r in rows] == [
        ("missed", "rb_b", 10.0), ("suggested_swap", "wr_b", 3.0)]
