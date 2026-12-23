from ffdo.engine import scorecard


def test_lineup_metric_counts_followed_status():
    outcomes = [
        scorecard.LineupOutcome(season=2026, week=1, recommended={}, actual=(), followed="full"),
        scorecard.LineupOutcome(season=2026, week=2, recommended={}, actual=(), followed="partial"),
        scorecard.LineupOutcome(season=2026, week=3, recommended={}, actual=(), followed="none"),
    ]
    result = scorecard.lineup_metric(outcomes, {}, {})
    assert result["weeks_resolved"] == 3
    assert result["weeks_full"] == 1
    assert result["weeks_partial"] == 1
    assert result["weeks_none"] == 1


def test_lineup_metric_sums_points_left_on_the_bench_when_not_followed():
    outcomes = [
        scorecard.LineupOutcome(
            season=2026, week=1, recommended={0: "recommended_p"},
            actual=("actual_p",), followed="none"),
    ]
    weekly_points = {
        (2026, 1): {
            "recommended_p": {"rec_yd": 100.0},  # 100 yards -> 10.0 pts at 0.1/yd
            "actual_p": {"rec_yd": 20.0},         # 20 yards -> 2.0 pts
        },
    }
    scoring_settings = {"rec_yd": 0.1}
    result = scorecard.lineup_metric(outcomes, weekly_points, scoring_settings)
    assert result["points_left_on_bench"] == 8.0


def _points_left(recommended, actual, points):
    outcome = scorecard.LineupOutcome(
        season=2026, week=1, recommended=recommended, actual=actual, followed="none")
    stats = {pid: {"rec_yd": p * 10} for pid, p in points.items()}
    return scorecard.lineup_metric(
        [outcome], {(2026, 1): stats}, {"rec_yd": 0.1})["points_left_on_bench"]


def test_lineup_metric_compares_lineup_totals_so_a_moved_starter_is_not_a_gain():
    """wr_a starts either way: only qb_b (12) for wr_b (10) was on offer."""
    assert _points_left({0: "wr_a", 1: "qb_b"}, ("wr_b", "wr_a"),
                        {"wr_a": 15.0, "wr_b": 10.0, "qb_b": 12.0}) == 2.0


def test_lineup_metric_advice_that_turned_out_worse_leaves_no_points():
    assert _points_left({0: "p_new"}, ("p_old",), {"p_new": 5.0, "p_old": 9.0}) == 0.0


def test_lineup_metric_ignores_slots_with_no_recommendation():
    """Rows saved by older versions hold None where nobody better existed."""
    assert _points_left({0: None, 1: "p_new"}, ("p_kept", "p_old"),
                        {"p_kept": 7.0, "p_new": 9.0, "p_old": 4.0}) == 5.0


def test_lineup_metric_fully_followed_weeks_contribute_no_points_left():
    outcomes = [
        scorecard.LineupOutcome(
            season=2026, week=1, recommended={0: "p1"}, actual=("p1",), followed="full"),
    ]
    result = scorecard.lineup_metric(outcomes, {}, {})
    assert result["points_left_on_bench"] == 0.0


def test_lineup_metric_missing_weekly_stats_defaults_to_zero_points():
    outcomes = [
        scorecard.LineupOutcome(
            season=2026, week=1, recommended={0: "p1"}, actual=("p2",), followed="none"),
    ]
    result = scorecard.lineup_metric(outcomes, {}, {})  # no weekly_points entry for (2026, 1)
    assert result["points_left_on_bench"] == 0.0


def test_lineup_metric_empty_outcomes():
    result = scorecard.lineup_metric([], {}, {})
    assert result == {
        "weeks_resolved": 0, "weeks_full": 0, "weeks_partial": 0,
        "weeks_none": 0, "points_left_on_bench": 0.0,
    }


def test_trade_metric_scopes_to_your_own_trades():
    outcomes = [
        scorecard.TradeOutcome(
            transaction_id="t1", roster_a_id=1, roster_b_id=2,
            side_a_value_at_trade=10.0, side_b_value_at_trade=10.0,
            side_a_current_value=15.0, side_b_current_value=10.0),
        scorecard.TradeOutcome(
            transaction_id="t2", roster_a_id=3, roster_b_id=4,  # not your trade
            side_a_value_at_trade=10.0, side_b_value_at_trade=10.0,
            side_a_current_value=5.0, side_b_current_value=10.0),
    ]
    result = scorecard.trade_metric(outcomes, your_roster_id=1)
    assert result["total_trades_in_league"] == 2
    assert result["your_trades"] == 1


def test_trade_metric_classifies_gained_lost_unchanged():
    outcomes = [
        scorecard.TradeOutcome(
            transaction_id="gained", roster_a_id=1, roster_b_id=2,
            side_a_value_at_trade=10.0, side_b_value_at_trade=10.0,
            side_a_current_value=20.0, side_b_current_value=10.0),
        scorecard.TradeOutcome(
            transaction_id="lost", roster_a_id=1, roster_b_id=2,
            side_a_value_at_trade=10.0, side_b_value_at_trade=10.0,
            side_a_current_value=2.0, side_b_current_value=10.0),
        scorecard.TradeOutcome(
            transaction_id="unchanged", roster_a_id=1, roster_b_id=2,
            side_a_value_at_trade=10.0, side_b_value_at_trade=10.0,
            side_a_current_value=10.2, side_b_current_value=10.0),
    ]
    result = scorecard.trade_metric(outcomes, your_roster_id=1)
    assert result["gained_value"] == 1
    assert result["lost_value"] == 1
    assert result["unchanged"] == 1


def test_trade_metric_reads_the_correct_side_when_you_are_roster_b():
    outcomes = [
        scorecard.TradeOutcome(
            transaction_id="t1", roster_a_id=1, roster_b_id=2,
            side_a_value_at_trade=10.0, side_b_value_at_trade=10.0,
            side_a_current_value=10.0, side_b_current_value=25.0),
    ]
    result = scorecard.trade_metric(outcomes, your_roster_id=2)
    assert result["gained_value"] == 1


def test_trade_metric_empty_outcomes():
    result = scorecard.trade_metric([], your_roster_id=1)
    assert result == {
        "total_trades_in_league": 0, "your_trades": 0,
        "gained_value": 0, "lost_value": 0, "unchanged": 0,
    }


def test_waiver_metric_win_rate_over_recommended_claims_only():
    outcomes = [
        scorecard.WaiverOutcome(won=True, recommended_bid=10.0, actual_bid=10),
        scorecard.WaiverOutcome(won=False, recommended_bid=5.0, actual_bid=5),
        scorecard.WaiverOutcome(won=True, recommended_bid=None, actual_bid=20),  # not our rec
    ]
    result = scorecard.waiver_metric(outcomes)
    assert result["recommended_claims"] == 2
    assert result["win_rate"] == 0.5


def test_waiver_metric_bid_delta_averages_actual_minus_recommended():
    outcomes = [
        scorecard.WaiverOutcome(won=True, recommended_bid=10.0, actual_bid=15),
        scorecard.WaiverOutcome(won=True, recommended_bid=10.0, actual_bid=5),
    ]
    result = scorecard.waiver_metric(outcomes)
    assert result["avg_bid_delta"] == 0.0


def test_waiver_metric_no_recommended_claims_returns_none_rates():
    outcomes = [scorecard.WaiverOutcome(won=True, recommended_bid=None, actual_bid=8)]
    result = scorecard.waiver_metric(outcomes)
    assert result["recommended_claims"] == 0
    assert result["win_rate"] is None
    assert result["avg_bid_delta"] is None


def test_waiver_metric_empty_outcomes():
    result = scorecard.waiver_metric([])
    assert result == {"recommended_claims": 0, "win_rate": None, "avg_bid_delta": None}


def test_draft_metric_counts_grades():
    outcomes = [
        scorecard.DraftOutcome(grade="GREAT"),
        scorecard.DraftOutcome(grade="GREAT"),
        scorecard.DraftOutcome(grade="GOOD"),
        scorecard.DraftOutcome(grade="POOR"),
        scorecard.DraftOutcome(grade=None),  # ungraded, e.g. auction with no bid amount
    ]
    result = scorecard.draft_metric(outcomes)
    assert result["picks_graded"] == 4
    assert result["grade_counts"] == {"GREAT": 2, "GOOD": 1, "FAIR": 0, "POOR": 1}


def test_draft_metric_empty_outcomes():
    result = scorecard.draft_metric([])
    assert result == {
        "picks_graded": 0,
        "grade_counts": {"GREAT": 0, "GOOD": 0, "FAIR": 0, "POOR": 0},
    }
