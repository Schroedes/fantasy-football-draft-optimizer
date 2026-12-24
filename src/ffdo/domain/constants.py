"""Constants that encode verified facts about Sleeper's data."""

from typing import Final

# Regular-season game count by season. The NFL moved 17 -> 18 games in 2024.
# Availability rates MUST normalize against this, never a constant.
SEASON_LENGTH: Final[dict[int, int]] = {
    2021: 17, 2022: 17, 2023: 17, 2024: 18, 2025: 18, 2026: 18,
}

# NFL bye weeks by season, under Sleeper's team abbreviations ("LAR", not
# nflverse's "LA"). This is the fallback: the app loads byes from nflverse's
# published schedule (`ffdo.api.app._load_bye_weeks`) and uses this table only
# when that file can't be reached or read. 2026 was generated from the same
# file on 2026-12-23, and tests/api/test_bye_weeks.py checks it against it.
NFL_BYE_WEEKS: Final[dict[int, dict[str, int]]] = {
    2026: {
        "ARI": 14, "ATL": 11, "BAL": 13, "BUF": 7, "CAR": 5, "CHI": 10, "CIN": 6, "CLE": 11,
        "DAL": 14, "DEN": 10, "DET": 6, "GB": 11, "HOU": 8, "IND": 13, "JAX": 7, "KC": 5,
        "LAC": 7, "LAR": 11, "LV": 13, "MIA": 6, "MIN": 6, "NE": 11, "NO": 8, "NYG": 8,
        "NYJ": 13, "PHI": 10, "PIT": 9, "SEA": 11, "SF": 8, "TB": 10, "TEN": 9, "WAS": 7,
    },
}

# Injury statuses that mean a player cannot take the field at all, shared
# by engine/ros_value.py (zeroes a rest-of-season value for these) and
# engine/weekly_lineup.py (excludes these entirely from a weekly solve --
# see that module's docstring for why exclusion, not zeroing, is correct
# there).
INJURY_OUT_STATUSES: Final[frozenset[str]] = frozenset({"IR", "PUP", "Out", "Sus"})

OFFENSE_POSITIONS: Final[frozenset[str]] = frozenset({"QB", "RB", "WR", "TE"})

# What players drafted at the nth spot of their position went on to produce in
# a season, stat by stat: `a - b * ln(n + 1.5)`, stored as (a, b). Missed games
# count as zeros, so it runs below the projections. engine/ros_value.py scores
# it with a league's settings to turn ADP into points.
# Fit by scripts/fit_adp_curve.py from data/snapshots/2026-08-22-draft-day,
# seasons 2022 to 2025, half-PPR ADP.
ADP_STAT_CURVE: Final[dict[str, dict[str, tuple[float, float]]]] = {
    "QB": {  # 89 players
        "pass_yd": (4140.522, 403.709),
        "pass_td": (30.441, 3.952),
        "pass_2pt": (0.623, -0.166),
        "pass_int": (10.809, 0.847),
        "rush_yd": (708.526, 175.971),
        "rush_td": (9.651, 2.745),
        "rush_2pt": (0.349, 0.061),
        "rec_yd": (0.318, -0.003),
        "rec_td": (0.080, 0.019),
        "rec": (0.369, 0.092),
        "fum_lost": (3.440, 0.364),
        "rush_fd": (45.333, 11.008),
        "rec_fd": (0.019, -0.001),
        "fum": (6.616, 0.036),
    },
    "RB": {  # 234 players
        "pass_yd": (2.224, 0.567),
        "pass_td": (0.165, 0.039),
        "pass_int": (0.015, 0.003),
        "rush_yd": (1620.356, 293.772),
        "rush_td": (12.762, 2.427),
        "rush_2pt": (0.476, 0.097),
        "rec_yd": (590.887, 114.965),
        "rec_td": (3.744, 0.800),
        "rec_2pt": (0.063, 0.004),
        "rec": (72.368, 13.191),
        "fum_lost": (2.313, 0.448),
        "rush_fd": (65.329, 11.000),
        "rec_fd": (22.963, 4.459),
        "fum": (3.622, 0.645),
    },
    "TE": {  # 86 players
        "pass_yd": (-4.341, -2.324),
        "pass_td": (-0.044, -0.024),
        "pass_int": (-0.031, -0.018),
        "rush_yd": (-24.635, -14.534),
        "rush_td": (-0.270, -0.181),
        "rec_yd": (1128.825, 226.907),
        "rec_td": (8.082, 1.661),
        "rec_2pt": (0.298, 0.032),
        "rec": (98.451, 17.851),
        "fum_lost": (0.369, 0.023),
        "rush_fd": (-0.542, -0.509),
        "rec_fd": (51.020, 10.639),
        "fum": (0.523, -0.034),
        "bonus_rec_te": (98.451, 17.851),
    },
    "WR": {  # 284 players
        "pass_yd": (2.325, 0.401),
        "pass_td": (0.030, 0.003),
        "pass_int": (-0.008, -0.007),
        "rush_yd": (28.960, 3.770),
        "rush_td": (0.364, 0.059),
        "rec_yd": (1758.800, 298.867),
        "rec_td": (10.877, 1.858),
        "rec_2pt": (0.253, 0.007),
        "rec": (131.136, 21.522),
        "fum_lost": (0.817, 0.126),
        "rush_fd": (1.392, 0.200),
        "rec_fd": (72.341, 12.161),
        "fum": (1.074, 0.114),
    },
}

# Empirically fit from real historical Sleeper stats via
# scripts/fit_age_curve.py -- mean change in points-per-game (under
# STANDARD_HALF_PPR scoring) from age N to age N+1, delta-method
# (survivorship-bias-aware; see engine/adjustments.py::fit_age_curve).
# Repurposed here for dynasty multi-year valuation (engine/dynasty_value.py)
# from its ORIGINAL use as a rejected redraft points-adjustment -- see
# docs/superpowers/specs/2026-09-12-valuation-model-design.md §0 for why
# a "no" for one question doesn't invalidate the data for a different one.
# Re-fit periodically via scripts/refresh_snapshot.py + scripts/fit_age_curve.py
# as more seasons of real data accumulate.
# Fit from data/snapshots/2026-09-12, seasons [2021, 2022, 2023, 2024, 2025, 2026].
# That snapshot directory is NOT tracked in git (see the 2026-09-12 sub-project's
# SDD ledger, Task 1's ruling) -- re-fitting from the older, tracked
# 2026-08-22-draft-day snapshot will NOT reproduce these exact values, since it
# covers different/fewer seasons. This is expected, not a bug.
DYNASTY_AGE_CURVE: Final[dict[str, dict[int, float]]] = {
    "C": {
        21: 0.0, 22: 0.0, 23: 0.0, 24: 0.0, 25: 0.0, 26: -0.0182,
        27: 0.0, 28: 0.0, 29: 0.0, 30: 0.0, 31: 0.0, 32: 0.0,
    },
    "CB": {
        19: 0.0, 20: 0.0, 21: 0.0, 22: 0.0319, 23: -0.0194, 24: 0.007,
        25: -0.0176, 26: 0.0008, 27: -0.0085, 28: 0.0072, 29: -0.0089,
        30: 0.0179, 31: 0.0, 32: 0.0, 33: 0.0, 34: 0.0,
    },
    "DB": {
        19: 0.0, 20: 0.0, 21: 0.0094, 22: -0.0077, 23: 0.0112, 24: -0.0056,
        25: -0.0023, 26: 0.0037, 27: -0.0032, 28: 0.0065, 29: -0.0126,
        30: 0.0, 31: 0.0441, 32: 0.0, 33: 0.0, 34: 0.0, 35: 0.0,
    },
    "DE": {
        21: 0.0, 22: 0.0, 23: -0.0093, 24: 0.0022, 25: 0.0064, 26: 0.0162,
        27: 0.0, 28: 0.0, 29: 0.0, 30: 0.0, 31: 0.0, 32: 0.0, 33: 0.0,
        34: 0.0, 35: -0.0392, 36: 0.0, 37: 0.0, 38: 0.0,
    },
    "DL": {
        21: 0.0, 22: 0.0268, 23: 0.0098, 24: 0.0141, 25: 0.0, 26: 0.0,
        27: 0.0, 29: 0.0, 30: 0.0, 31: 0.0,
    },
    "DT": {
        20: 0.0, 21: 0.0, 22: -0.0107, 23: 0.0141, 24: -0.0017, 25: 0.0103,
        26: -0.0128, 27: 0.0116, 28: -0.0033, 29: 0.0, 30: 0.0, 31: 0.0,
        32: 0.0, 33: 0.0, 34: 0.0, 35: 0.0,
    },
    "FB": {
        18: 0.0, 22: -0.675, 23: 0.1575, 24: 0.3689, 25: -0.1523,
        26: -0.3339, 27: -0.0053, 28: -0.4279, 29: -0.2142, 30: -0.0766,
        31: 0.1101, 32: 0.9765, 33: -0.1824,
    },
    "FS": {25: 0.0},
    "G": {
        21: 0.0, 22: 0.0, 23: 0.0, 24: 0.0014, 25: -0.014, 26: -0.0022,
        27: 0.0, 28: 0.0, 29: 0.0, 30: 0.0, 31: 0.0,
    },
    "K": {
        21: 0.0, 22: 0.0, 23: 0.0, 24: 0.0, 25: 0.0, 26: 0.0, 27: 0.0,
        28: 0.0, 29: 0.0025, 30: 0.0, 31: 0.0, 32: 0.0, 33: 0.0, 34: 0.0,
        35: 0.0, 36: 0.0, 37: 0.0, 38: 0.0, 39: 0.0,
    },
    "LB": {
        19: 0.0, 20: 0.0, 21: 0.001, 22: 0.0, 23: 0.0007, 24: 0.0025,
        25: -0.001, 26: -0.0057, 27: -0.0035, 28: -0.0015, 29: 0.0,
        30: 0.0, 31: 0.0, 32: -0.0038, 33: -0.0027, 34: 0.0, 35: 0.0,
    },
    "LS": {
        20: 0.0, 21: 0.0, 23: 0.0, 24: 0.0, 25: 0.0, 26: 0.0, 27: 0.0,
        28: 0.0, 29: 0.0, 30: 0.0, 31: 0.0, 32: 0.0, 33: 0.0, 34: 0.0,
        35: 0.0, 36: 0.0, 37: 0.0, 38: 0.0,
    },
    "NT": {21: 0.0, 22: 0.0, 23: 0.0, 24: 0.0, 28: 0.0, 29: 0.0},
    "OG": {
        23: 0.0, 24: 0.0, 25: 0.0, 26: 0.0, 27: 0.0, 28: 0.0, 29: 0.0,
        30: 0.0, 31: 0.0, 32: -0.0294, 33: 0.0441, 34: 0.0,
    },
    "OL": {
        21: -0.0025, 22: 0.01, 23: -0.0037, 24: -0.0016, 25: 0.0034,
        26: 0.0, 27: -0.0231, 28: 0.0, 29: 0.0, 30: 0.0, 31: 0.0015,
        32: -0.0024, 33: 0.0, 34: 0.0, 38: 0.0, 39: 0.0,
    },
    "OT": {
        22: 0.0, 23: 0.0, 24: 0.0493, 25: -0.0986, 26: 0.0, 27: 0.0,
        28: 0.0, 29: 0.0, 30: 0.0, 31: 0.0, 32: 0.0,
    },
    "P": {
        20: 0.0, 21: 0.0, 22: -0.0722, 23: 0.0301, 24: 0.0074, 25: -0.0327,
        26: -0.0166, 27: 0.0225, 28: -0.0165, 29: -0.0053, 30: 0.004,
        31: 0.0212, 32: -0.0207, 33: 0.0709, 34: -0.0216, 35: 0.0558,
        36: -0.0424, 37: 0.0,
    },
    "QB": {
        21: -0.8013, 22: 3.1739, 23: -1.6631, 24: -0.4403, 25: -0.4058,
        26: 0.3809, 27: 0.5588, 28: -1.3864, 29: -1.8028, 30: -1.1651,
        31: 1.8465, 32: -0.3352, 33: -1.8307, 34: 1.2926, 35: -5.3298,
        36: -1.3033, 37: 2.5832, 38: -1.6835, 39: -1.2042, 40: -3.6906,
    },
    "RB": {
        19: 0.2222, 20: 1.1309, 21: 0.169, 22: 0.0228, 23: 0.0565,
        24: -0.6424, 25: -0.697, 26: -0.9339, 27: -1.4228, 28: -0.3564,
        29: -0.1183, 30: -3.5313, 31: -2.3644,
    },
    "SS": {24: 0.0, 25: 0.0, 26: 0.0, 27: 0.0, 28: 0.0},
    "T": {
        20: 0.0412, 21: -0.0412, 22: -0.0573, 23: 0.0, 24: -0.0137,
        25: 0.0162, 26: -0.0246, 27: -0.0013, 28: 0.0139, 29: -0.0036,
        30: -0.0431, 31: -0.1077, 32: 0.0, 33: 0.0, 34: 0.0, 35: 0.0,
        36: 0.0,
    },
    "TE": {
        20: -2.2282, 21: -0.608, 22: 0.5444, 23: 0.2101, 24: 0.1225,
        25: -0.415, 26: -0.4551, 27: -0.1471, 28: -0.6691, 29: -0.9826,
        30: -0.0482, 31: -0.9445, 32: 0.5468, 33: -3.9096, 34: -0.0518,
        36: -0.5471, 37: -0.7471, 38: -0.6, 39: -0.0412,
    },
    "WR": {
        19: -1.4534, 20: 0.7248, 21: 0.3995, 22: -0.1336, 23: 0.1011,
        24: -0.0639, 25: -1.041, 26: -0.4242, 27: -0.5784, 28: -1.7157,
        29: -1.9996, 30: -1.1826, 31: -2.3586, 32: -0.3354, 33: -4.8344,
        34: 0.0,
    },
}

# What a rookie pick is worth on the app's own player-value scale, by round and
# slot in a 12-team draft. From 635 real rookie drafts: each pick's average
# value over three seasons, smoothed so an earlier pick is never worth less
# than a later one (docs/research/optimizer-research-report.md, section 3).
# The report publishes 1.01-1.04, 1.06, 1.08, 1.10, 1.12, 2.03 and 2.06 onward;
# the slots between are straight-line interpolated.
# Do NOT paste scripts/fit_pick_value.py output here: that fit used only two
# leagues' drafts and was mostly noise (it priced 1.08 at -54 and 1.12 at +21).
PICK_VALUE_CURVE: Final[dict[int, dict]] = {
    1: {"exact": {1: 74.0, 2: 70.0, 3: 66.0, 4: 57.0, 5: 45.5, 6: 34.0,
                  7: 30.0, 8: 26.0, 9: 24.5, 10: 23.0, 11: 22.0, 12: 21.0},
        "round_avg": 41.1},
    2: {"exact": {1: 18.7, 2: 16.3, 3: 14.0, 4: 9.3, 5: 4.7, 6: 0.0,
                  7: 0.0, 8: 0.0, 9: 0.0, 10: 0.0, 11: 0.0, 12: 0.0},
        "round_avg": 5.3},
    3: {"exact": {}, "round_avg": 0.0},
    4: {"exact": {}, "round_avg": 0.0},
    5: {"exact": {}, "round_avg": 0.0},
}

# Fit from Task 3's real run -- paste the EXACT printed output here,
# including its leading comment line recording how many observations/
# league-seasons/MIN_SAMPLE/BUCKET_WIDTH it was fit from. Do not hand-edit
# the pasted values.
# Fit from 423 real waiver observations across 6 league-seasons, MIN_SAMPLE=3, BUCKET_WIDTH=10
FAAB_BID_CURVE: Final[dict[int, float]] = {
    -170: 0.0,
    -140: 0.0065,
    -130: 0.0635,
    -120: 0.005,
    -110: 0.0946,
    -100: 0.0249,
    -90: 0.059,
    -80: 0.0285,
    -70: 0.0519,
    -60: 0.0965,
    -50: 0.0534,
    -40: 0.0667,
    -30: 0.1416,
    -20: 0.0842,
    -10: 0.1251,
    0: 0.0708,
    10: 0.1503,
    20: 0.0814,
    30: 0.3184,
    40: 0.05,
}

# Scoring keys excluded from offense classification even when they match an
# offense-vocabulary prefix or bare key. `fum_rec`/`fum_rec_td` are credited
# to defensive/special-teams units, never to an offensive player. `pass_int_td`
# is different in kind -- it IS a passer (offensive) stat by name, but is
# excluded anyway because it also appears on real DEF rows (cross-position
# ambiguity), matching the identical exclusion already applied in
# `is_defense_scoring_key`'s docstring below. In all cases: never credited,
# even when the key appears in a league's scoring settings.
_DEFENSIVE_ONLY: Final[frozenset[str]] = frozenset({
    "fum_rec", "fum_rec_td", "pass_int_td",
})

_OFFENSE_PREFIXES: Final[tuple[str, ...]] = ("pass_", "rush_", "rec_", "bonus_")

# Bare keys (no prefix) that still score for an offensive player. `st_td`
# is included because Sleeper credits return touchdowns to the returner,
# which is verified by the Task 5 golden test.
_OFFENSE_BARE: Final[frozenset[str]] = frozenset({"rec", "fum", "fum_lost", "st_td"})


def is_offense_scoring_key(key: str) -> bool:
    """True if `key` scores for an offensive player."""
    if key in _DEFENSIVE_ONLY:
        return False
    return key.startswith(_OFFENSE_PREFIXES) or key in _OFFENSE_BARE


# Points-allowed and yards-allowed brackets (`pts_allow_*`, `yds_allow_*`)
# are deliberately NOT recognized here. Sleeper's season *projections* for
# these brackets look like placeholder noise rather than a real weekly
# forecast -- e.g. the top-projected 2026 DEF unit shows real turnover
# projections (52 sacks, 15 INTs) alongside `pts_allow_0: 1.0` and `gp:
# 1.0`, inconsistent with a genuine per-week bracket forecast for a
# projected starter. A league's points/yards-allowed scoring weights go
# unused for projection-based valuation as a result -- excluded rather
# than guessed wrong, the same philosophy `vor.compute` already applies to
# a position with no replacement level. See design doc §3.2.
#
# `def_kr_td` / `def_pr_td` (kickoff/punt-return touchdown) are
# deliberately NOT recognized, despite being real Sleeper-vocabulary keys
# a league can weight nonzero. Verified against the real 2026 projections
# snapshot (`data/snapshots/2026-08-22-draft-day/projections_2026.json.gz`):
# `def_kr_td` appears on 8 real rostered WR/RB rows (e.g. Rashid Shaheed,
# KaVontae Turpin, Jadarian Price) -- Sleeper credits kickoff/punt-return
# touchdowns to the individual returner, not exclusively to the team-DEF
# entity, so this key can fire for BOTH a DEF row and a real offensive
# skill-position player. `score_stats` has no position parameter (the
# whole point of Approach A), so there is no safe way to recognize this key
# only for DEF -- recognizing it here would silently give a return
# specialist +6 (or whatever a league weights it) they aren't owed. The
# real Sleeper-vocabulary key for punt returns is bare `pr_td` (not
# `def_pr_td`, which never appears in real data at all, in projections or
# actuals) -- `pr_td` was independently verified to leak onto real
# offensive WR rows the same way (e.g. Marvin Mims, 2026 projections), so
# it is excluded for the identical reason and is not listed here either.
# Net effect: a league's return-TD weight for team DEF goes unused, a
# real, documented trade-off (same shape as the points-allowed exclusion
# above), not a silent gap.
#
# `def_st_ff` / `def_st_fum_rec` were investigated (per design doc §6.2's
# mandated golden test) as candidate additions -- they are real Sleeper
# keys, appear at nonzero weight in a real connected league, and (unlike
# `def_kr_td`) never appear on offensive rows. They are deliberately NOT
# added, however: verified against every real 2025 DEF stat line
# (`stats_2025.json.gz`), `def_st_ff` is always <= the bare `ff` value for
# the same team-week, and `def_st_fum_rec` is always <= the bare `fum_rec`
# value, with zero exceptions -- they are the special-teams-play SUBSET of
# the already-recognized `ff`/`fum_rec` totals, not an additive category.
# Confirmed empirically: recomputing the golden test with `def_st_ff`/
# `def_st_fum_rec` added on top of `ff`/`fum_rec` makes the reproduction
# of Sleeper's own `pts_half_ppr` measurably WORSE (mean unexplained
# residual rises from ~2.9 to ~4.2 points/team after backing out the
# points-allowed component), confirming double-counting rather than a
# missing category.
_DEFENSE_BARE: Final[frozenset[str]] = frozenset({
    "sack", "int", "fum_rec", "blk_kick", "safe", "ff",
    "def_td", "def_st_td", "def_fum_td",
})


def is_defense_scoring_key(key: str) -> bool:
    """True if `key` scores for a team-defense (`DEF`) player.

    `pass_int_td` (an interception returned for a touchdown, credited
    against the passer) is also deliberately unrecognized here and in
    `is_offense_scoring_key`. Verified against real data: it appears on 24
    real QB rows in the 2025 actual-stats snapshot AND on real DEF rows in
    the 2026 projections snapshot -- the same cross-position ambiguity as
    `def_kr_td`/`pr_td` above, just smaller in magnitude (rare, 1-2 points
    typically). Excluded rather than guessed onto one side or the other.
    """
    return key in _DEFENSE_BARE


_KICKING_PREFIXES: Final[tuple[str, ...]] = ("fgm_", "fgmiss_")
_KICKING_BARE: Final[frozenset[str]] = frozenset({
    "fgm", "fga", "fgmiss", "xpm", "xpa", "xpmiss",
})


def is_kicking_scoring_key(key: str) -> bool:
    """True if `key` scores for a kicker (`K`) player.

    Prefix-matching `fgm_`/`fgmiss_` sweeps in every distance bracket
    (`fgm_20_29`, `fgm_50p`, `fgm_60p`, ...) plus a few non-scoring
    magnitude fields (`fgm_yds`, `fgm_lng`, `fgm_pct`) that happen to share
    the prefix. That over-match is harmless: `score_stats` only sums keys a
    league's `scoring_settings` actually assigns a weight to, and no real
    league scores kicking by total FG yardage or long-FG distance rather
    than by make/miss count -- so those extra keys are never weighted in
    practice.
    """
    return key.startswith(_KICKING_PREFIXES) or key in _KICKING_BARE


# Verified to reproduce Sleeper's 2025 `pts_half_ppr` for >=98% of players
# scoring 50+ points. Used ONLY as a golden-test target (Task 5).
STANDARD_HALF_PPR: Final[dict[str, float]] = {
    "pass_yd": 0.04, "pass_td": 4, "pass_int": -1, "pass_2pt": 2,
    "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
    "rec": 0.5, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2,
    "fum_lost": -2, "st_td": 6,
}
