"""Dynasty: no hindsight in values or trades, and the simulator plays fair."""
import numpy as np
import pandas as pd
import pytest

import dynasty as D
import dynasty_sim as S
from data import SEASON_START


def test_rankings_are_dated_before_the_decision():
    for y in D.YEARS:
        assert D.asof("dsf", SEASON_START[y]).scrape_date.max() < pd.Timestamp(SEASON_START[y])
    with pytest.raises(LookupError):
        D.asof("dsf", "2020-06-01")


def test_honest_age_curve_ignores_later_seasons(monkeypatch):
    real, base = D.age_steps(), D.honest_curve(2023)
    fake = real.copy()
    fake.loc[fake.season + 1 >= 2023, "step"] = 99.0
    monkeypatch.setattr(D, "age_steps", lambda: fake)
    assert D.honest_curve(2023) == base and D.honest_curve(2026) != base


def test_decision_columns_do_not_see_results(monkeypatch):
    real = D.cohort(2023)
    monkeypatch.setattr(D, "production", lambda y, key="dynasty": pd.DataFrame({"var": pd.Series(dtype=float)}))
    blind = D.cohort(2023)
    cols = ["pid", "market", "redraft", "app", "app_honest", "app_none", "age", "rookie"]
    pd.testing.assert_frame_equal(real[cols], blind[cols])
    assert blind.y0.sum() == 0 < real.y0.sum()


def rosters(t):
    return [list(range(q, 264, 12)) for q in range(12)]


def test_partner_never_gets_the_lower_ranked_player_and_rosters_stay_whole():
    t = S.year(2024)
    m = t["lg"]["market"]
    for prem in (0.0, .15):
        a = rosters(t)
        b = [list(r) for r in a]
        S.trade(b, 3, -t["lg"]["app"], t, 3, premium=prem)
        out, came = set(a[3]) - set(b[3]), set(b[3]) - set(a[3])
        assert 0 < len(came) == len(out) and sorted(sum(a, [])) == sorted(sum(b, []))
        assert np.sort(m[list(out)]).sum() + prem * len(out) <= np.sort(m[list(came)]).sum() + 1e-9


def test_pick_sale_never_beats_the_going_price():
    t = S.year(2024)
    a = rosters(t)
    b = [list(r) for r in a]
    q = S.pick_trade(b, 3, -t["lg"]["app"], t, 1, 0, 5)
    new = (set(b[3]) - set(a[3])).pop()
    assert q != 3 and new in a[q] and t["lg"]["market"][new] >= np.log(S.PRICE[0] + 5)


def test_trading_plans_do_not_look_at_results():
    t = S.year(2024)
    blank = {**t, "act": np.zeros_like(t["act"]), "wp": np.zeros_like(t["wp"])}
    for name, f in S.POLICIES.items():
        if f is None:
            continue
        x, y = rosters(t), rosters(t)
        S.trade(x, 2, f(t, 0), t, 3), S.trade(y, 2, f(blank, 0), blank, 3)
        assert x == y, name


def test_no_seat_has_an_edge_without_trading():
    r = pd.concat([pd.DataFrame(S.one((n, o, 0, "dynasty", (0,), 0.0, 1.0, ("hold", "random"))), columns=S.COLS) for n, o in enumerate(S.leagues()[:3])])
    w = r[r.seat == 0].pivot_table(index=["league", "season"], columns="policy", values="title")
    assert (w["hold"] - w["random"]).abs().max() < 1e-12  # zero trades must equal holding exactly
