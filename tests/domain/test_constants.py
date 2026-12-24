from ffdo.domain.constants import (
    DYNASTY_POINTS_KEPT, INJURY_OUT_STATUSES, OFFENSE_POSITIONS,
)


def test_injury_out_statuses_covers_the_known_hard_outs():
    assert INJURY_OUT_STATUSES == {"IR", "PUP", "Out", "Sus"}


def test_points_kept_covers_every_age_at_the_offensive_positions():
    assert set(DYNASTY_POINTS_KEPT) == set(OFFENSE_POSITIONS)
    for by_age in DYNASTY_POINTS_KEPT.values():
        assert list(by_age) == list(range(min(by_age), max(by_age) + 1))


def test_players_keep_less_of_their_points_the_older_they_are():
    for by_age in DYNASTY_POINTS_KEPT.values():
        shares = list(by_age.values())
        assert shares == sorted(shares, reverse=True)
        assert 0.0 < shares[-1] and shares[0] < 1.1


def test_running_backs_fade_first_and_quarterbacks_last():
    at_30 = {position: by_age[30] for position, by_age in DYNASTY_POINTS_KEPT.items()}
    assert at_30["RB"] < at_30["WR"] < at_30["TE"] < at_30["QB"]


from ffdo.domain.constants import PICK_VALUE_CURVE


def test_pick_value_curve_every_round_has_a_round_avg_fallback():
    for rnd, tiers in PICK_VALUE_CURVE.items():
        assert "round_avg" in tiers, f"round {rnd} has no round_avg fallback"


def test_pick_value_curve_never_goes_below_zero():
    for tiers in PICK_VALUE_CURVE.values():
        for key, val in tiers.items():
            for v in (val.values() if key == "exact" else [val]):
                assert 0.0 <= v < 100.0


def test_pick_value_curve_matches_the_research_report():
    """The values the report publishes (docs/research/optimizer-research-report.md,
    section 3, "Dynasty"); the slots between them are interpolated."""
    published = {(1, 1): 74, (1, 2): 70, (1, 3): 66, (1, 4): 57, (1, 6): 34, (1, 8): 26,
                 (1, 10): 23, (1, 12): 21, (2, 3): 14, (2, 6): 0, (2, 12): 0}
    for (rnd, slot), value in published.items():
        assert PICK_VALUE_CURVE[rnd]["exact"][slot] == value


def test_pick_value_curve_round_avg_is_the_mean_of_its_slots():
    for tiers in PICK_VALUE_CURVE.values():
        exact = tiers["exact"]
        if exact:
            assert abs(tiers["round_avg"] - sum(exact.values()) / len(exact)) < 0.1


def test_pick_value_curve_rounds_are_positive_integers():
    for rnd in PICK_VALUE_CURVE:
        assert isinstance(rnd, int) and rnd >= 1


from ffdo.domain.constants import FAAB_BID_CURVE


def test_faab_bid_curve_keys_are_ints():
    for bucket in FAAB_BID_CURVE:
        assert isinstance(bucket, int)


def test_faab_bid_curve_values_are_plausible_bid_fractions():
    for pct in FAAB_BID_CURVE.values():
        assert 0.0 <= pct < 5.0


def test_faab_bid_curve_is_not_empty():
    assert len(FAAB_BID_CURVE) > 0
