"""Rebuild every headline number from the archived raw files.   python scripts/research/run_all.py [--clean]

--clean first deletes everything derived (cache, csv, json, logs), so nothing stale can survive. Raw downloads are kept.
Logs go to data/research/logs/. Steps that use all processor cores run one after another; the light ones share a slot.
"""
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE.parents[1] / "data" / "research"
STEPS = [
    ["weekly.py"], ["opponents.py"], ["tables.py"], ["auction_prices.py"], ["auction.py"],
    ["diagnose.py", "|", "projections_eval.py", "|", "adp_leak.py", "|", "ros_eval.py", "|", "chopped_history.py"],
    ["history.py"], ["exp_lineup.py"], ["exp_winprob.py"],
    ["exp_ml.py weekly 0"], ["exp_ml.py weekly 1"], ["exp_ml.py weekly 2"], ["exp_ml.py preseason"],
    ["exp_ros.py 10"], ["exp_ros.py 0"], ["exp_ros_mix.py"],
    ["auction_history.py", "|", "price_info.py", "|", "stress.py lineup", "|", "stress.py season"],
    ["exp_snake.py real boomers"], ["exp_snake.py real espn"], ["exp_snake.py synth boomers"], ["exp_snake.py synth espn"],
    ["exp_snake.py synth boomers --hold"], ["exp_snake.py synth espn --hold"],
    ["exp_auction.py real"], ["exp_auction.py synth"], ["exp_auction.py synth --hold"],
    ["chopped.py"], ["chopped.py --real"], ["replay.py --placebo --reps 120"], ["stress.py snake"],
    ["pool_snake.py opponents", "|", "pool_auction.py"], ["pool_snake.py replay"], ["pool_chopped.py --sim"], ["pool_moves.py"], ["pool_moves.py superflex"],
    ["dynasty.py"], ["dynasty_picks.py"], ["dynasty_sim.py 40"],
]


def go(cmd):
    t = time.time()
    log = RES / "logs" / (cmd.replace(".py", "").replace(" --", "_").replace(" ", "_") + ".txt")
    with open(log, "w") as f:
        rc = subprocess.run([sys.executable, "-W", "ignore", str(HERE / cmd.split()[0]), *cmd.split()[1:]], stdout=f, stderr=subprocess.STDOUT).returncode
    print(f"{'ok  ' if rc == 0 else 'FAIL'} {time.time() - t:5.0f}s  {cmd}", flush=True)
    return rc


if __name__ == "__main__":
    if "--clean" in sys.argv:
        for f in [*(RES / "cache").glob("*"), *(RES / "logs").glob("*.txt"), *RES.glob("*.csv"), *RES.glob("*.json")]:
            if f.name not in ("pool.parquet", "pool_older.parquet") and not f.name.startswith("crawl_"):  # the league search: only the network can rebuild it
                f.unlink()
    (RES / "logs").mkdir(exist_ok=True)
    (RES / "cache").mkdir(exist_ok=True)
    bad = 0
    for s in STEPS:
        jobs = [c for c in s if c != "|"]
        with ThreadPoolExecutor(3) as ex:
            bad += sum(rc != 0 for rc in ex.map(go, jobs))
    sys.exit(bad)
