"""The app's dynasty value as it was when the research report tested it, up to version 0.1.15. Kept so the report can be rebuilt.
engine/dynasty_value.py replaced it: this age curve only saw players who played in both seasons, so nobody in it ever retires."""
from ffdo.domain.constants import SEASON_LENGTH
from ffdo.engine.adjustments import expected_games_missed

HORIZON_YEARS, DISCOUNT_RATE = 5, .15
# Change in points per game from each age to the next.
AGE_CURVE = {
    "QB": {21: -0.8013, 22: 3.1739, 23: -1.6631, 24: -0.4403, 25: -0.4058, 26: 0.3809, 27: 0.5588, 28: -1.3864, 29: -1.8028, 30: -1.1651, 31: 1.8465, 32: -0.3352, 33: -1.8307, 34: 1.2926, 35: -5.3298, 36: -1.3033, 37: 2.5832, 38: -1.6835, 39: -1.2042, 40: -3.6906},
    "RB": {19: 0.2222, 20: 1.1309, 21: 0.169, 22: 0.0228, 23: 0.0565, 24: -0.6424, 25: -0.697, 26: -0.9339, 27: -1.4228, 28: -0.3564, 29: -0.1183, 30: -3.5313, 31: -2.3644},
    "TE": {20: -2.2282, 21: -0.608, 22: 0.5444, 23: 0.2101, 24: 0.1225, 25: -0.415, 26: -0.4551, 27: -0.1471, 28: -0.6691, 29: -0.9826, 30: -0.0482, 31: -0.9445, 32: 0.5468, 33: -3.9096, 34: -0.0518, 36: -0.5471, 37: -0.7471, 38: -0.6, 39: -0.0412},
    "WR": {19: -1.4534, 20: 0.7248, 21: 0.3995, 22: -0.1336, 23: 0.1011, 24: -0.0639, 25: -1.041, 26: -0.4242, 27: -0.5784, 28: -1.7157, 29: -1.9996, 30: -1.1826, 31: -2.3586, 32: -0.3354, 33: -4.8344, 34: 0.0},
}


def annuity_value(current_full, profile, history, age_curve, *, current_season, horizon_years=HORIZON_YEARS, discount_rate=DISCOUNT_RATE):
    if profile.age is None:
        return current_full

    season_length = SEASON_LENGTH[current_season]
    missed = expected_games_missed(history, profile.position, current_season=current_season)
    survival = 1.0 - (missed / season_length)

    position_curve = age_curve.get(profile.position, {})
    total_value = current_full
    total_weight = 1.0
    cumulative_delta = 0.0
    for year in range(1, horizon_years + 1):
        delta_ppg = position_curve.get(profile.age + year - 1, 0.0)
        cumulative_delta += delta_ppg * season_length
        year_value = max(0.0, current_full + cumulative_delta)
        weight = survival / (1.0 + discount_rate) ** year
        total_value += year_value * weight
        total_weight += weight

    return total_value / total_weight
