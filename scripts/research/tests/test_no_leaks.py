"""These fail if information from after the decision date can reach a decision."""
import pickle

import numpy as np
import pandas as pd
import pytest

import sim
import snake
import tables
import weekly
from data import CACHE, SEASON_START, asof_ecr, espn_proj, weekly_stats
from ros_eval import app_level


@pytest.mark.parametrize("season", range(2020, 2027))
def test_expert_ranks_are_dated_before_kickoff(season):
    d = asof_ecr("ro", SEASON_START[season])
    assert (d.scrape_date < pd.Timestamp(SEASON_START[season])).all()


def test_missing_scrape_raises_instead_of_using_a_later_one():
    with pytest.raises(LookupError):
        asof_ecr("ro", "2016-09-01")


def test_rank_curve_uses_only_earlier_seasons(tmp_path, monkeypatch):
    tables.curve_points("boomers", 2023)
    tab = pickle.loads((tables.CACHE / "rank_points_boomers.pkl").read_bytes())
    want = dict(tables.curve_points("boomers", 2023))
    for y in tab:
        if y >= 2023:
            tab[y] = tab[y].assign(pts=tab[y].pts * 50 + 999)
    (tmp_path / "rank_points_boomers.pkl").write_bytes(pickle.dumps(tab))
    monkeypatch.setattr(tables, "CACHE", tmp_path)
    monkeypatch.setattr(tables, "_curve_cache", {})
    got = tables.curve_points("boomers", 2023)
    assert all(np.allclose(got[p], want[p]) for p in want)


@pytest.mark.parametrize("season", [2023, 2026])
def test_overwritten_espn_season_projections_are_not_used(season):
    """ESPN replaced these two files after the fact. The table must not contain their values."""
    e = espn_proj()
    assert len(e[(e.season == season) & (e.week == 0) & (e.source == "proj")])  # they exist in the archive
    assert tables.build("boomers", season)["df"].espn.isna().all()


def _setup():
    lab = snake.Lab("boomers", [2024], reps=1)
    t, c = lab.tabs[2024], lab.cfg
    z = np.zeros((1, 1))
    adp = t["df"].adp.to_numpy(float)
    ros = sim.draft_one(adp, t["pos"], c.teams, c.rounds, np.array(c.ded), c.flex, lab.need, lab.t0, lab.t1, 5, -1, -1, adp, np.full(4, .15), .85, 0., snake.CAPS, z, z, np.zeros(4), 0., adp, lab.t0, lab.t1, 0)[:, :c.rounds]
    return lab, t, c, ros


def _season(lab, t, c, ros, act, wp):
    L = sim.ros_level(wp, t["df"].adp_pts.to_numpy() / 16.0)
    return sim.season(ros, act, wp, t["pos"], L, c.teams, np.array(c.ded), c.flex, 0, 5, 2.5, 0, 1, 1., 1, 1., lab.repl[2024], 0)


def test_simulated_managers_never_see_results():
    """If no decision depends on results, scores are linear in them: S(a) + S(b) == S(a + b)."""
    lab, t, c, ros = _setup()
    rng = np.random.default_rng(0)
    a, b = t["act"], rng.normal(size=t["act"].shape) * 30
    sa, sb, sab = (_season(lab, t, c, ros, x, t["wp"])[0] for x in (a, b, a + b))
    assert np.allclose(sa + sb, sab)


def test_simulated_managers_never_see_later_weeks():
    lab, t, c, ros = _setup()
    wp = t["wp"].copy()
    wp[:, 9:] = np.random.default_rng(1).permutation(wp[:, 9:])
    x, y = _season(lab, t, c, ros, t["act"], t["wp"])[0], _season(lab, t, c, ros, t["act"], wp)[0]
    assert np.allclose(x[:, :9], y[:, :9]) and not np.allclose(x[:, 9:], y[:, 9:])


def test_app_rest_of_season_value_uses_only_played_weeks():
    t = tables.build("boomers", 2024)
    act = t["act"].copy()
    act[:, 6:] = 777
    assert np.allclose(app_level(t)[:, :7], app_level({**t, "act": act})[:, :7])


def test_lineup_models_do_not_learn_from_the_holdout():
    d = weekly.panel()
    d = d[d.season.between(2019, 2024)]
    want = weekly.models(d)[0]
    e = d.copy()
    e.loc[e.season >= 2023, "act"] = 500.0  # corrupt holdout results only (lagged features were built before this)
    got = weekly.models(e)[0]
    for c in ("ecr_pts", "blend3", "S+E+vegas", "ML"):
        assert np.allclose(want[c].fillna(-1), got[c].fillna(-1)), c


def test_lagged_features_exclude_the_current_week():
    d = weekly.panel()
    d = d[(d.season == 2024) & (d.gp > 0)].sort_values(["pid", "week"])
    first = d.groupby("pid").head(1)
    assert first.l3_act.isna().all() and first.ytd_xfp.isna().all()
    g = d.groupby("pid").act.transform(lambda s: s.shift(1).expanding().mean())
    m = d.ytd_act.notna()
    assert np.allclose(d.ytd_act[m], g[m])


def test_2026_stops_at_week_15():
    w = weekly_stats()
    assert w[w.season == 2026].week.max() <= 15
    import replay
    assert replay.LAST == 15


def test_nflverse_features_ignore_the_target_week_and_later():
    """Erase or corrupt everything from week 9 of 2024 on: features for weeks up to 9 must not move."""
    from exp_ml import extras, game_logs
    logs = game_logs()
    k = pd.read_parquet(CACHE / "weekly_models.parquet", columns=["season", "week", "pid", "pos", "team", "oppo"])
    k = k[(k.season == 2024) & (k.week <= 9)].reset_index(drop=True)
    late = logs.t >= 202409
    bad = logs.copy()
    num = [c for c in bad.select_dtypes("number") if c not in ("season", "week", "t")]
    bad[num] = bad[num].astype(float)
    bad.loc[late, num] = 999.0
    a = extras(k, logs)
    pd.testing.assert_frame_equal(a, extras(k, bad))
    pd.testing.assert_frame_equal(a, extras(k, logs[~late]))
    bad = logs.copy()
    bad.loc[bad.t == 202408, "target_share"] = 9.0
    assert not a.n_target_share.equals(extras(k, bad).n_target_share)  # the check can fail: earlier weeks do matter


def test_weekly_learning_only_uses_finished_windows():
    from exp_ros import known
    d = pd.DataFrame([(2023, 13), *[(2024, w) for w in range(3, 14)], (2025, 3)], columns=["season", "week"])
    k = known(d, 2024, 9)
    assert (k[k.season == 2024].week + 3 < 9).all() and set(k[k.season == 2024].week) == {3, 4, 5}
    assert not (k.season == 2025).any()


def test_rest_of_season_inputs_ignore_later_results(monkeypatch):
    """Change every result and projection from week 8 on: inputs for decisions up to week 8 must not move, targets must."""
    import exp_ros
    d = pd.read_parquet(CACHE / "ml_panel.parquet")
    d = d[d.season == 2024]
    b = d.copy()
    b.loc[b.week >= 8, "act"] = 50.0
    b.loc[b.week >= 9, "avg"] = 40.0
    out = []
    for x in (d, b):
        monkeypatch.setattr(exp_ros.pd, "read_parquet", lambda *_a, x=x, **_k: x.copy())
        monkeypatch.setattr(exp_ros, "last_week", lambda y: 17)
        z = exp_ros.make_panel()
        out.append(z[z.week <= 8].set_index(["week", "pid"]).sort_index())
    cols = [c for c in exp_ros.CORE if c in out[0]]
    pd.testing.assert_frame_equal(out[0][cols], out[1][cols])
    assert not out[0].fut.equals(out[1].fut)
