"""Does Sleeper's historical ADP contain anything learned after the season started?
If drafts held after Week 1 were averaged in, ADP would lean toward players who surprised in Week 1, compared with
FantasyPros ranks scraped before kickoff. Same regression for the date-stamped FFC ADP as a control."""
import numpy as np
import pandas as pd

from data import SEASON_START, asof_ecr
from tables import build

rows = []
for y in range(2020, 2026):
    t = build("boomers", y)
    d = t["df"].copy()
    late = asof_ecr("ro", SEASON_START[y]).ecr  # last scrape before kickoff
    d["ecr2"] = late.reindex(d.index)
    d["w1"] = t["act"][:, 0] - t["wp"][:, 0]
    d["rest"] = t["act"][:, 1:].sum(1) - .75 * (d.proj.to_numpy())
    d = d[(d.adp < 180) & d.ecr2.notna() & (t["wp"][:, 0] > 0)]
    for src in ("adp", "ffc", "ecr"):
        g = d[d[src].notna()]
        lean = np.log(g.ecr2 + 6) - np.log(g[src] + 6)  # >0: this source likes him more than the final pre-kickoff rankings
        rows.append({"season": y, "src": src, "corr with week-1 surprise": lean.corr(g.w1, method="spearman"),
                     "corr with rest-of-season surprise": lean.corr(g.rest, method="spearman"), "n": len(g)})
r = pd.DataFrame(rows)
print(r.pivot(index="season", columns="src", values="corr with week-1 surprise").round(3).to_string())
print(r.groupby("src")[["corr with week-1 surprise", "corr with rest-of-season surprise"]].agg(["mean", "sem"]).round(3).to_string())
for y, n in ((2023, "Puka Nacua"), (2023, "Kyren Williams"), (2023, "Aaron Rodgers"), (2023, "J.K. Dobbins"), (2023, "Cooper Kupp"), (2021, "J.K. Dobbins"), (2021, "Gus Edwards"), (2021, "Raheem Mostert"), (2022, "Dak Prescott"), (2020, "James Robinson"), (2024, "J.K. Dobbins"), (2024, "Alvin Kamara"), (2024, "Puka Nacua"), (2025, "Quinshon Judkins"), (2025, "Xavier Worthy")):
    d = build("boomers", y)["df"]
    q = d[d.name == n]
    late = asof_ecr("ro", SEASON_START[y]).ecr
    print(y, n, "sleeper", q.adp.round(0).tolist(), "ffc", q.ffc.round(0).tolist(), "ecr(Sep 2)", q.ecr.round(0).tolist(), "ecr(kickoff)", [round(late.get(i, np.nan)) if i in late.index else None for i in q.index])
