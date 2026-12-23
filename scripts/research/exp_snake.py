"""Snake experiments. python scripts/research/exp_snake.py synth|real|power boomers|espn

synth: 600 independent seasons (tune boards 2018-22, or --hold for 2023-25 boards and donors) = structure test.
real : eight real seasons, tune 2018-22 vs holdout 2023-25.
power: smallest title-odds difference each test bed can detect (80% power, 5% two-sided = 2.8 standard errors).
"""
import sys

from snake import *

proj = lambda t: .83 * t["df"].proj.to_numpy()  # noqa: E731
app_adp = lambda p: (lambda t, c: {**p(t, c), "madp": t["df"].adp_half.to_numpy(float), "mt": (8.0, 0.0), "gap": c.teams})  # noqa: E731


def capped(p, caps):
    return lambda t, c: {**p(t, c), "caps": np.array(caps)}


def dur_policy(p, weight=1.0):
    """Durability as the season view applies it: value lost to expected missed games, from the previous seasons' games."""
    def f(t, c):
        d = p(t, c)
        y = t["season"]
        gp = []
        for back in (1, 2, 3):
            if y - back >= 2018:
                b = build(c.key, y - back)
                played = pd.Series((b["act"] != 0).sum(1) / 16.0, index=b["df"].index).clip(upper=1)
                gp.append(played.reindex(t["df"].index))
        if not gp:
            return d
        miss = 1 - pd.concat(gp, axis=1).mean(axis=1)
        prior = miss.groupby(t["df"].pos).transform("mean")
        m = (.5 * miss + .5 * prior).fillna(prior).fillna(.15)
        return {**d, "val": d["val"] - weight * np.clip(d["val"], 0, None) * (m - prior).fillna(0).to_numpy()}
    return f


BEST = anchored(.5, proj, look=.5)
POLICIES = {
    "current tool (follow its plan)": lambda t, c: tool(t, c),
    "current tool (its cost-of-waiting table)": app_adp(vor_policy(proj, look=1.0)),
    "expert rankings": ecr_policy,
    "room's ADP, no reaching": adp_policy,
    "average opponent": human,
    "1 +calibrated opponents": vor_policy(proj, look=1.0),
    "2 +deeper replacement level": vor_policy(proj, "mid", look=1.0),
    "3 +market anchor (50/50), no waiting term": anchored(.5, proj, look=0.),
    "4 PROPOSED: anchor + half waiting term": BEST,
    "4b proposed, app's tau/ADP/full round": app_adp(BEST),
    "4c proposed, one QB one TE": capped(BEST, (1, 8, 8, 1)),
    "4d proposed, up to 3 QB/TE": capped(BEST, (3, 7, 7, 3)),
    "4e proposed + durability": dur_policy(BEST),
    "4f proposed, bench weight .4": anchored(.5, proj, look=.5, bench=.4),
    "4g proposed, shallow replacement": anchored(.5, proj, "starters", look=.5),
}


def show(res, base="current tool (follow its plan)"):
    s = summarize(res, base)
    for k in ("title", "d_title", "se_title", "playoff", "d_playoff", "se_playoff"):
        s[k] *= 100
    print(s[["title", "d_title", "se_title", "up_title", "playoff", "d_playoff", "se_playoff", "d_ppw", "se_ppw"]].round(2).to_string(), flush=True)
    return s


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    what, key = sys.argv[1:3]
    hold = "--hold" in sys.argv
    if what in ("synth", "power"):
        ys = [2023, 2024, 2025] if hold else [2018, 2019, 2020, 2021, 2022]
        lab = SynthLab(key, ys, worlds=600, perms=25, truth=truth_mix(.6), seed=12 if hold else 11)
        P = POLICIES if what == "synth" else {k: POLICIES[k] for k in ("current tool (follow its plan)", "room's ADP, no reaching")}
        res = {k: lab.run(p) for k, p in P.items()}
        print(f"\n{key}: {len(lab.seasons)} simulated seasons, boards {ys}")
        s = show(res)
        s.to_csv(DATA_OUT / f"snake_{what}_{key}{'_hold' if hold else ''}.csv")
    if what in ("real", "power"):
        lab = Lab(key, list(range(2018, 2026)), reps=40, perms=40, jitter=6.0)
        P = POLICIES if what == "real" else P
        res = {k: lab.run(p) for k, p in P.items()}
        for nm, ys in (("tune 2018-22", range(2018, 2023)), ("holdout 2023-25", range(2023, 2026)), ("all", range(2018, 2026))):
            if what == "power" and nm != "all":
                continue
            print(f"\n{key} real seasons, {nm}")
            r = show({k: v[v.season.isin(ys)] for k, v in res.items()})
            r.to_csv(DATA_OUT / f"snake_real_{key}_{nm.split()[0]}.csv")
            if what == "power":
                print("MDE real: %.1f title points | MDE simulated: %.1f" % (2.8 * r.se_title.iloc[1], 2.8 * s.se_title.iloc[1]))
