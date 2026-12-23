"""Auction experiments. python scripts/research/exp_auction.py synth|real [--hold] [--grid]"""
import sys

from auction import *
from snake import summarize

proj = lambda t: .83 * t["df"].proj.to_numpy()  # noqa: E731


def tool_bids(**kw):
    def f(t, c):
        v = np.clip(engine_vor(t["df"].proj.to_numpy(), t, c), 0, None)
        slots = c.teams * c.rounds
        return {"fair": 1 + v * (c.teams * 200 - slots) / np.sort(v)[::-1][:slots].sum(), **kw}
    return f


def blend(w, depth="starters", **kw):
    """w on my own value dollars, 1-w on what this room usually pays."""
    return lambda t, c: {"fair": w * vor_dollars(proj(t), t, c, depth) + (1 - w) * room_price(t), **kw}


POLICIES = {
    "current tool (bid to its adjusted $)": tool_bids(),
    "average opponent": lambda t, c: {"fair": room_price(t), "me": False},
    "market: bid room price": blend(0.),
    "blend 50/50": blend(.5),
    "blend 50/50, bench $6": blend(.5, bench=6.),
    "blend 50/50, bench $10": blend(.5, bench=10.),
    "blend, stars tilt .15": blend(.5, tilt=.15),
    "blend, stars tilt .3": blend(.5, tilt=.3),
    "blend, balanced tilt -.15": blend(.5, tilt=-.15),
    "PROPOSED: blend, bid 10% under": blend(.5, shade=.9),
    "blend, bid 10% over": blend(.5, shade=1.1),
    "blend, nominate pricey unwanted": blend(.5, nom=1),
    "blend, nominate own targets": blend(.5, nom=2),
    "blend, spend evenly harder (pace 1)": blend(.5, pace=1.),
    "tool, bid 10% under": tool_bids(shade=.9),
    "tool, stars tilt .3": tool_bids(tilt=.3),
    "tool, bench $6": tool_bids(bench=6.),
}
GRID = {"current tool (bid to its adjusted $)": tool_bids(),
        **{f"w{w} tilt{g} bench{b:.0f}": blend(w, tilt=g, bench=b) for w in (.25, .5, .75) for g in (0., .15, .3) for b in (2., 6.)}}


def show(res):
    base = "current tool (bid to its adjusted $)"
    s = summarize(res, base)
    for k in ("title", "d_title", "se_title", "playoff", "d_playoff", "se_playoff"):
        s[k] *= 100
    x = pd.DataFrame({k: v[["top1", "top2", "cheap", "unspent"]].mean() for k, v in res.items()}).T
    print(s[["title", "d_title", "se_title", "up_title", "playoff", "d_playoff", "se_playoff", "d_ppw", "se_ppw"]].join(x).round(2).to_string(), flush=True)
    return s


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    what = sys.argv[1]
    hold = "--hold" in sys.argv
    P = GRID if "--grid" in sys.argv else POLICIES
    if what == "synth":
        ys = [2023, 2024, 2025] if hold else [2018, 2019, 2020, 2021, 2022]
        a = Auction(SynthLab("pvegas", ys, worlds=400, perms=25, truth=truth_mix(.6), seed=22 if hold else 21), reps=1)
        print(f"{400} simulated seasons, boards {ys}")
        show({k: a.run(p) for k, p in P.items()}).to_csv(RES / f"auction_synth{'_hold' if hold else ''}{'_grid' if '--grid' in sys.argv else ''}.csv")
    else:
        a = Auction(Lab("pvegas", list(range(2018, 2026)), perms=40), reps=30, jitter=.06)
        res = {k: a.run(p) for k, p in P.items()}
        for nm, ys in (("tune 2018-22", range(2018, 2023)), ("holdout 2023-25", range(2023, 2026)), ("all", range(2018, 2026))):
            print("\nreal seasons,", nm)
            show({k: v[v.season.isin(ys)] for k, v in res.items()}).to_csv(RES / f"auction_real_{nm.split()[0]}.csv")
