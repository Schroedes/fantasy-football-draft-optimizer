"""Attempts to break the main findings.   python scripts/research/stress.py snake|lineup|season"""
import sys

import numpy as np
import pandas as pd


def snake():
    from exp_snake import BEST, POLICIES, Lab, SynthLab, anchored, summarize, tool, truth_mix, proj
    base = "tool"
    T = POLICIES["current tool (follow its plan)"]
    print("A. leave one real season out: gain in title points of the proposed draft over the app's plan")
    for key in ("boomers", "espn"):
        lab = Lab(key, list(range(2018, 2026)), reps=25, perms=40, jitter=6.)
        a, b = lab.run(T), lab.run(BEST)
        d = 100 * (b.groupby("season").title.mean() - a.groupby("season").title.mean())
        print(f"  {key}: by season {d.round(1).to_dict()} | mean {d.mean():+.1f}; dropping the best season {d.drop(d.idxmax()).mean():+.1f}, the worst {d.drop(d.idxmin()).mean():+.1f}")
        # B. the same test with dated expert rankings in place of ESPN's projections (the source whose dates I cannot prove)
        lab = Lab(key, list(range(2020, 2026)), reps=25, perms=40, jitter=6.)
        ec = lambda t: t["df"].ecr_pts.to_numpy()  # noqa: E731
        r = summarize({base: lab.run(lambda t, c: tool(t, c, "ecr_pts")), "new": lab.run(anchored(.5, ec, look=.5)),
                       "new, market = FFC ADP (dated)": lab.run(anchored(.5, ec, look=.5, col="ffc"))}, base)
        print(f"  {key}: B. built on scrape-dated expert rankings instead, 2020-25: anchored {100 * r.d_title.iloc[1]:+.1f} (se {100 * r.se_title.iloc[1]:.1f}, {r.up_title.iloc[1]}); "
              f"also with dated FFC ADP as the market {100 * r.d_title.iloc[2]:+.1f} (se {100 * r.se_title.iloc[2]:.1f}, {r.up_title.iloc[2]})")
    print("C. simulated seasons: does it need opponents who follow ADP this closely?")
    for m in (.5, 1., 2., 4.):
        lab = SynthLab("boomers", [2018, 2019, 2020, 2021, 2022], worlds=300, perms=25, truth=truth_mix(.6))
        lab.t0, lab.t1 = lab.t0 * m, lab.t1 * m
        r = summarize({base: lab.run(T), "new": lab.run(BEST), "adp": lab.run(POLICIES["room's ADP, no reaching"])}, base)
        print(f"  opponents' spread x{m}: proposed {100 * r.d_title.iloc[1]:+.1f} (se {100 * r.se_title.iloc[1]:.1f}), pure ADP {100 * r.d_title.iloc[2]:+.1f}")
    print("D. does it need the market to be informative? simulated truth = my projections only / market only")
    for w in (1., 0.):
        lab = SynthLab("boomers", [2018, 2019, 2020, 2021, 2022], worlds=300, perms=25, truth=truth_mix(w))
        r = summarize({base: lab.run(T), "new": lab.run(BEST)}, base)
        print(f"  weight of projections in the truth {w:.0f}: {100 * r.d_title.iloc[1]:+.1f} (se {100 * r.se_title.iloc[1]:.1f})")


def lineup():
    from data import CACHE
    x = pd.read_parquet(CACHE / "lineups.parquet")
    app = "app (S, flex by VOR)"
    for c in ("S", "S+E", "blend3", "ML"):
        d = (x[c] - x[app]).groupby([x.season, x.week]).mean().groupby(level=0).mean()
        nl = {l: round((g[c] - g[app]).mean(), 2) for l, g in x.groupby("league")}
        print(f"{c:6s} minus app by season {d.round(2).to_dict()} | drop best season {d.drop(d.idxmax()).mean():+.2f} | by league {nl}")
    r = x[x.league.isin(["pvegas", "boomers", "espn"])]
    for c in ("S", "S+E", "blend3"):
        d = (r[c] - r[app]).groupby([r.season, r.week]).mean()
        print(f"redraft leagues only, {c}: {d.mean():+.2f} (se {d.std() / np.sqrt(len(d)):.2f})")
    print("what the second source adds ON TOP of the FLEX fix (and expert ranks on top of that)")
    for nm, g in (("all leagues", x), ("redraft leagues", r)):
        for a, b in (("S+E", "S"), ("blend3", "S"), ("blend3", "S+E")):
            w = (g[a] - g[b]).groupby([g.season, g.week]).mean()
            h = w.loc[2023:]
            print(f"  {nm}, {a} minus {b}: {w.mean():+.2f} (se {w.std() / np.sqrt(len(w)):.2f}); 2022-26 {w.loc[2022:].mean():+.2f}; held-back {h.mean():+.2f} (se {h.std() / np.sqrt(len(h)):.2f}); by season {w.groupby(level=0).mean().round(2).to_dict()}")
    rng = np.random.default_rng(0)  # placebo: randomly swapping which method is which must give nothing
    s = rng.random(len(x)) < .5
    d = np.where(s, x["S+E"] - x[app], x[app] - x["S+E"])
    print(f"placebo (labels shuffled): {pd.Series(d).groupby([x.season.to_numpy(), x.week.to_numpy()]).mean().mean():+.2f}")


def season():
    import diagnose as D
    from leagues import ME
    for sh in (.4, .65, .9):
        tot, out = 0, []
        for n in ("pvegas", "boomers", "espn", "gdk", "roomtemp"):
            lg, reg, d = D.ladder(n)
            W, act, ap, med = D.record(reg, lg.median)
            seeds = list(((act + med) + d.PF / 1e5).sort_values(ascending=False).index)
            if ME[n] not in seeds[:6]:
                continue
            m = W.mean()
            X = (W - m) + m.mean() + (m - m.mean()) * sh / .65
            o = D.title_odds(X, seeds[:6], ME[n], sims=6000)
            tot += o
            out.append(f"{n} {o:.0%}")
        print(f"season scoring kept at {sh:.0%} in the playoffs: {', '.join(out)}; expected titles {tot:.2f}")


if __name__ == "__main__":
    {"snake": snake, "lineup": lineup, "season": season}[sys.argv[1]]()
