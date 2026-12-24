"""The "Room ADP mix" option for snake drafts, off by default.

Ranks players halfway between our value and the room's ADP, minus half of what
waiting would still get you, against opponents who pick as in real drafts. It is
strategy 4 of scripts/research/exp_snake.py. It gained 3 to 4 points of title
chance in the owner's leagues and nothing in 437 drafts of other leagues, so it
is there to try, not to rely on. The usual board doesn't use this module.

Simulations are arrays with a row per simulated draft; see engine/opponents.py.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import numpy as np

from ffdo.domain.constants import OFFENSE_POSITIONS
from ffdo.domain.models import DraftState, ValuedPlayer
from ffdo.engine import roster as roster_engine
from ffdo.engine.opponents import (
    BENCH, DEEP_BENCH, FLEX, IN_REACH, STARTER, RosterShape, need_state, room_picks,
    roster_shape, survival_rates)
from ffdo.engine.replacement import replacement_levels
from ffdo.engine.ros_value import market_points
from ffdo.engine.snake_plan import _pick_no_for, _slot_for_pick, _your_draft_slot

OUR_SHARE: Final = 0.5
WAITING_SHARE: Final = 0.5  # how much of the next turn's best player counts against a pick
PROJECTION_SHARE: Final = 0.83  # what players score of their projection, missed games included
BENCH_DEPTH: Final = 0.5  # replacement level sits halfway into the benches
UNDRAFTED_ADP: Final = 400.0
FEWEST_WITH_ADP: Final = 10  # players needed to fit ADP to points

# What a player at a position is worth to your roster, by need state.
_WEIGHT: Final = {STARTER: 1.0, FLEX: 0.85, BENCH: 0.15, DEEP_BENCH: 0.075}
_MOST_OF: Final = {"QB": 2, "RB": 7, "WR": 7, "TE": 2, "K": 1, "DEF": 1}


@dataclass(frozen=True, slots=True)
class MixedValue:
    """Season points above replacement."""
    ours: float
    room: float
    mix: float


@dataclass(frozen=True, slots=True)
class SnakeMix:
    values: dict[str, MixedValue]
    scores: dict[str, float | None]  # available players; None: no room for him
    survival: dict[str, float]  # still there at your next turn
    cost_of_waiting: dict[str, dict[str, float]]
    plan: dict | None


def mixed_values(
    valued: Mapping[str, ValuedPlayer], adp: Mapping[str, float], league,
) -> dict[str, MixedValue]:
    """Empty if too few players have an ADP to say what one is worth."""
    positions = {pid: vp.profile.position for pid, vp in valued.items()}

    def above_replacement(points: dict[str, float]) -> dict[str, float]:
        levels = replacement_levels(points, positions, league, bench_depth=BENCH_DEPTH)
        return {pid: pts - levels[positions[pid]] for pid, pts in points.items()}

    ours = {pid: PROJECTION_SHARE * vp.adjusted_points for pid, vp in valued.items()}
    implied = market_points(adp, {pid: vp.profile for pid, vp in valued.items()}, league)
    consensus = above_replacement({
        pid: (points + implied.get(pid, 0.0)) / 2 for pid, points in ours.items()})
    drafted = [pid for pid in valued
               if positions[pid] in OFFENSE_POSITIONS
               and adp.get(pid, np.inf) <= league.num_teams * league.roster_size]
    if len(drafted) < FEWEST_WITH_ADP:
        return {}
    slope, level = np.polyfit(np.log([adp[pid] + 6 for pid in drafted]),
                              [consensus[pid] for pid in drafted], 1)
    if slope >= 0:
        return {}  # an ADP that says nothing about points

    out = {}
    for pid, own in above_replacement(ours).items():
        room = float(level + slope * np.log(min(adp.get(pid, np.inf), UNDRAFTED_ADP) + 6))
        out[pid] = MixedValue(own, room, OUR_SHARE * own + (1 - OUR_SHARE) * room)
    return out


def position_weights(counts: np.ndarray, shape: RosterShape, picks_left: int) -> np.ndarray:
    """What one more player at each position is worth to your roster, from 0 to 1."""
    state = need_state(counts, shape)
    weights = np.vectorize(_WEIGHT.get, otypes=[float])(state)
    most = np.array([_MOST_OF.get(pos, np.inf) + (spots if pos == "QB" else 0)
                     for pos, spots in zip(shape.positions, shape.flex, strict=True)])
    weights[counts >= most] = 0.0
    # Rosters deeper than those limits still have to be filled with somebody.
    deep = np.array([_WEIGHT[DEEP_BENCH] if pos in OFFENSE_POSITIONS else 0.0
                     for pos in shape.positions])
    weights = np.where(weights.any(axis=1, keepdims=True), weights, deep)
    to_fill = np.clip(shape.dedicated - counts, 0, None).sum(axis=1, keepdims=True)
    return np.where((to_fill >= picks_left) & (state != STARTER), 0.0, weights)


def _expected_best(value, pos, rates, gone, positions: int) -> np.ndarray:
    """Per position, the expected value of the best player still there, never
    below zero, when each lasts with probability exp(-rate)."""
    order = np.argsort(-value, kind="stable")
    stays = np.where(gone, 0.0, np.exp(-rates))[:, order]
    worth = np.clip(value[order], 0.0, None)
    out = np.zeros((len(gone), positions))
    for p in range(positions):
        at = pos[order] == p
        here = stays[:, at]
        all_better_gone = np.cumprod(1 - here, axis=1)
        all_better_gone = np.hstack([np.ones((len(gone), 1)), all_better_gone[:, :-1]])
        out[:, p] = (here * all_better_gone * worth[at]).sum(axis=1)
    return out


def choose(
    value: np.ndarray, adp: np.ndarray, pos: np.ndarray, gone: np.ndarray,
    counts: np.ndarray, shape: RosterShape, *,
    pick_no: int, opponent_picks: int, picks_left: int,
) -> np.ndarray:
    """The column you should take at `pick_no` in each simulation, or -1, with
    `opponent_picks` before your turn after that."""
    weights = position_weights(counts, shape, picks_left)
    later = np.zeros(weights.shape)
    if opponent_picks > 0:
        rates = survival_rates(adp, gone, pick_no, opponent_picks)
        later = _expected_best(value, pos, rates, gone, len(shape.positions))
    score = weights[:, pos] * (value - WAITING_SHARE * later[:, pos])
    score = np.where(gone | (weights[:, pos] == 0), -np.inf, score)
    best = score.argmax(axis=1)
    return np.where(np.isfinite(score.max(axis=1)), best, -1)


@dataclass(frozen=True, slots=True)
class _Room:
    """The draft as it stands. Columns are the players who could still go, by ADP."""
    ids: list[str]
    value: np.ndarray
    adp: np.ndarray
    pos: np.ndarray
    shape: RosterShape
    counts: np.ndarray  # [draft slot, position]
    next_pick: int
    teams: int

    def slot(self, pick_no: int) -> int:
        return _slot_for_pick(pick_no, self.teams) - 1

    def opponent_picks(self, gone, counts, pick_no: int, rng) -> None:
        """One opponent's turn in every simulation, written into the arrays."""
        slot = self.slot(pick_no)
        picked = room_picks(self.adp, self.pos, gone, counts[:, slot], pick_no, self.shape, rng)
        self.take(gone, counts, slot, picked)

    def take(self, gone, counts, slot: int, picked) -> None:
        sims = np.flatnonzero(picked >= 0)
        gone[sims, picked[sims]] = True
        counts[sims, slot, self.pos[picked[sims]]] += 1

    def start(self, sims: int) -> tuple[np.ndarray, np.ndarray]:
        return (np.zeros((sims, len(self.ids)), dtype=bool),
                np.repeat(self.counts[None], sims, axis=0))


def _position_counts(player_ids, valued, shape: RosterShape) -> np.ndarray:
    held = Counter(valued[pid].profile.position for pid in player_ids if pid in valued)
    return np.array([held[pos] for pos in shape.positions])


def _room(valued, values, adp, state: DraftState, league) -> _Room:
    drafted = state.drafted_player_ids()
    shape = roster_shape(league)
    next_pick = max((p.pick_no for p in state.picks), default=0) + 1
    left = sorted((pid for pid in valued if pid not in drafted),
                  key=lambda pid: (adp.get(pid, np.inf), pid))
    # Nobody beyond these can be taken before the draft is over.
    picks_to_come = max(0, league.num_teams * league.roster_size - next_pick + 1)
    keep = set(left[:picks_to_come + IN_REACH])
    for pos in shape.positions:
        here = [pid for pid in left if valued[pid].profile.position == pos]
        keep.update(sorted(here, key=lambda pid: -values[pid].mix)[:IN_REACH])
    ids = [pid for pid in left if pid in keep]

    by_slot: dict[int, list[str]] = {}
    for p in state.picks:
        by_slot.setdefault(_slot_for_pick(p.pick_no, league.num_teams), []).append(p.player_id)
    return _Room(
        ids=ids,
        value=np.array([values[pid].mix for pid in ids]),
        adp=np.array([adp.get(pid, 999.0) for pid in ids]),
        pos=np.array([shape.positions.index(valued[pid].profile.position) for pid in ids],
                     dtype=int),
        shape=shape,
        counts=np.array([_position_counts(by_slot.get(slot + 1, ()), valued, shape)
                         for slot in range(league.num_teams)]),
        next_pick=next_pick, teams=league.num_teams)


def _simulate_waiting(room: _Room, until: list[int], yours: set[int], sims, rng):
    """Who is gone just before each pick number in `until`, when you pass."""
    gone, counts = room.start(sims)
    seen = {}
    for pick_no in range(room.next_pick, max(until) + 1):
        if pick_no in until:
            seen[pick_no] = gone.copy()
        if pick_no not in yours and pick_no < max(until):
            room.opponent_picks(gone, counts, pick_no, rng)
    return seen


def _cost_of_waiting(room: _Room, gone: np.ndarray) -> dict[str, dict[str, float]]:
    out = {}
    for index, position in enumerate(room.shape.positions):
        at = room.pos == index
        if not at.any():
            continue
        value = room.value[at]
        best = value.max()
        expected = np.where(gone[:, at], value.min(), value).max(axis=1).mean()
        out[position] = {"best_now": round(float(best), 2),
                         "expected_next": round(float(expected), 2),
                         "cost": round(float(best - expected), 2) + 0.0}  # no "-0.0"
    return out


def _plan(room: _Room, your_picks: list[int], your_slot: int, mine: dict[str, ValuedPlayer],
          valued, league, sims: int, rng) -> dict:
    if not your_picks:
        return {"picks": [], "sims_run": 0, "expected_starting_vor": round(
            roster_engine.team_lineup(mine, league).starting_vor, 1)}
    gone, counts = room.start(sims)
    counts[:, your_slot - 1] = _position_counts(mine, valued, room.shape)
    taken = []
    for pick_no in range(room.next_pick, your_picks[-1] + 1):
        if pick_no not in your_picks:
            room.opponent_picks(gone, counts, pick_no, rng)
            continue
        after = your_picks[len(taken) + 1:]
        picked = choose(
            room.value, room.adp, room.pos, gone, counts[:, your_slot - 1], room.shape,
            pick_no=pick_no, opponent_picks=after[0] - pick_no - 1 if after else 0,
            picks_left=1 + len(after))
        room.take(gone, counts, your_slot - 1, picked)
        taken.append(picked)

    rows = []
    for turn, (pick_no, picked) in enumerate(zip(your_picks, taken, strict=True), 1):
        ids = [room.ids[i] for i in picked if i >= 0]
        if not ids:
            continue
        [(position, position_n)] = Counter(
            valued[pid].profile.position for pid in ids).most_common(1)
        [(player, player_n)] = Counter(
            pid for pid in ids if valued[pid].profile.position == position).most_common(1)
        rows.append({
            "pick_no": pick_no,
            "picks_from_now": turn,
            "most_likely_position": position,
            "position_hit_rate": round(position_n / sims, 3),
            "most_likely_player_id": player,
            "most_likely_player_name": valued[player].profile.full_name,
            "player_hit_rate": round(player_n / sims, 3),
        })
    # On our own value, so that it compares with the usual plan's.
    totals = [
        roster_engine.team_lineup(
            mine | {room.ids[i]: valued[room.ids[i]] for i in picks if i >= 0}, league
        ).starting_vor
        for picks in np.array(taken).T]
    return {"picks": rows, "expected_starting_vor": round(sum(totals) / sims, 1),
            "sims_run": sims}


def build(
    valued: Mapping[str, ValuedPlayer],
    adp: Mapping[str, float],
    state: DraftState,
    league,
    roster_id: int | None,
    *,
    plan_sims: int = 200,
    survival_sims: int = 1000,
) -> SnakeMix | None:
    """Everything the board shows with the switch on, or None without enough ADP."""
    values = mixed_values(valued, adp, league)
    if not values:
        return None
    room = _room(valued, values, adp, state, league)
    # Seeded, so that the order only changes when somebody picks.
    rng = np.random.default_rng(room.next_pick)

    mine = {p.player_id: valued[p.player_id] for p in state.picks
            if roster_id is not None and p.roster_id == roster_id and p.player_id in valued}
    your_slot = _your_draft_slot(state, roster_id)
    your_picks = [] if your_slot is None else [
        pick_no for pick_no in (_pick_no_for(r, your_slot, league.num_teams)
                                for r in range(1, league.roster_size + 1))
        if pick_no >= room.next_pick]

    # The turn you're deciding on, and the one after it. Without them, a full
    # round, as on the usual board.
    a_round_on = room.next_pick + league.num_teams
    turn = your_picks[0] if your_picks else room.next_pick
    after = your_picks[1] if len(your_picks) > 1 else a_round_on
    next_turn = after if turn <= room.next_pick else turn
    no_wait = len(your_picks) == 1 or after - turn == 1
    seen = _simulate_waiting(room, [next_turn, after], set(your_picks), survival_sims, rng)
    survival = 1 - seen[next_turn].mean(axis=0)
    waiting = _cost_of_waiting(room, np.zeros_like(seen[after]) if no_wait else seen[after])

    weights = np.zeros(len(room.shape.positions))
    picks_left = len(your_picks) if your_slot is not None else league.roster_size - len(mine)
    if picks_left > 0:
        weights = position_weights(
            _position_counts(mine, valued, room.shape)[None], room.shape, picks_left)[0]
    worth = dict(zip(room.shape.positions, weights, strict=True))
    drafted = state.drafted_player_ids()
    scores: dict[str, float | None] = {}
    for pid in valued:
        if pid in drafted:
            continue
        position = valued[pid].profile.position
        later = 0.0 if no_wait else max(0.0, waiting[position]["expected_next"])
        scores[pid] = None if worth[position] == 0 else float(
            worth[position] * (values[pid].mix - WAITING_SHARE * later))

    return SnakeMix(
        values=values, scores=scores,
        survival={pid: 1.0 for pid in scores} | {
            pid: float(p) for pid, p in zip(room.ids, survival, strict=True)},
        cost_of_waiting=waiting,
        plan=None if your_slot is None else _plan(
            room, your_picks, your_slot, mine, valued, league, plan_sims, rng))
