"""Frozen types shared by every layer. No I/O, no Sleeper JSON keys."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple

# Roster slots that never hold a player who can actually contribute points
# to a starting lineup. IR/TAXI are reserve spots, not eligible for any real
# position, so a label match against them (`greedy_fill_slots`,
# `weekly_lineup.diff`, `slot_aligned_starters`) can never fill them --
# leaving them in `starting_slots` produces a permanent, always-empty
# phantom row rather than an outright wrong recommendation, but it's still
# wrong to display as if it were a real slot.
NON_STARTING_SLOTS = frozenset({"BN", "IR", "TAXI"})


@dataclass(frozen=True, slots=True)
class PlayerProfile:
    player_id: str
    first_name: str
    last_name: str
    position: str
    team: str | None
    age: int | None
    years_exp: int | None
    injury_status: str | None
    active: bool

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@dataclass(frozen=True, slots=True)
class SeasonStatLine:
    player_id: str
    season: int
    games_played: int
    season_length: int
    stats: Mapping[str, float]

    @property
    def games_missed(self) -> int:
        return max(0, self.season_length - self.games_played)


class GamesSoFar(NamedTuple):
    """This season's games. The missed ones include those he was ruled out of;
    he was available for the others, or on injured reserve: the feed doesn't
    tell those two apart."""

    played: int
    missed: int
    ruled_out: int = 0


@dataclass(frozen=True, slots=True, eq=False)
class NflHistory:
    """Past NFL seasons, one entry per player and season in every array, sorted
    by player and then season. `games` is 0 for a season he sat out."""
    player: np.ndarray
    position: np.ndarray
    season: np.ndarray
    age: np.ndarray       # on December 31 of that season
    years: np.ndarray     # seasons since his first
    pick: np.ndarray      # overall NFL draft pick, 0 if undrafted
    games: np.ndarray
    stats: Mapping[str, np.ndarray]   # by Sleeper's stat names


@dataclass(frozen=True, slots=True)
class DraftedPlayer:
    pick: int             # overall NFL draft pick, 0 if undrafted
    born: date | None


@dataclass(frozen=True, slots=True)
class SeasonProjection:
    player_id: str
    season: int
    stats: Mapping[str, float]
    last_modified: datetime | None


@dataclass(frozen=True, slots=True)
class MarketADP:
    player_id: str
    season: int
    adp: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class LeagueProfile:
    league_id: str
    season: int
    num_teams: int
    roster_positions: tuple[str, ...]
    scoring_settings: Mapping[str, float]
    budget: int | None
    name: str = ""
    status: str = ""

    @property
    def starting_slots(self) -> tuple[str, ...]:
        return tuple(p for p in self.roster_positions if p not in NON_STARTING_SLOTS)

    @property
    def roster_size(self) -> int:
        return len(self.roster_positions)


def make_league_key(provider: str, provider_league_id: str, season: int) -> str:
    return f"{provider}:{provider_league_id}:{season}"


@dataclass(frozen=True, slots=True)
class TrackedLeague:
    league_key: str
    provider: str
    provider_league_id: str
    season: int
    name: str
    user_id: str
    roster_id: int | None
    draft_id: str
    draft_type: str
    draft_status: str
    num_teams: int
    budget: int | None
    rounds: int
    roster_positions: tuple[str, ...]
    scoring_settings: Mapping[str, float]
    fmt: str
    format_override: str | None
    raw_settings: Mapping[str, Any]
    is_mock: bool
    tracked_at: str
    last_refreshed_at: str

    @property
    def resolved_format(self) -> str:
        return self.format_override or self.fmt

    @property
    def starting_slots(self) -> tuple[str, ...]:
        return tuple(p for p in self.roster_positions if p not in NON_STARTING_SLOTS)

    @property
    def roster_size(self) -> int:
        return len(self.roster_positions)


@dataclass(frozen=True, slots=True)
class ProviderCredential:
    provider: str
    user_identifier: str
    espn_s2: str | None
    swid: str | None
    updated_at: str


@dataclass(frozen=True, slots=True)
class DiscoveredLeague:
    provider: str
    provider_league_id: str
    season: int
    name: str
    num_teams: int
    draft_type: str
    fmt: str
    draft_status: str
    already_tracked: bool


@dataclass(frozen=True, slots=True)
class DraftPick:
    pick_no: int
    round: int
    draft_slot: int
    roster_id: int | None
    picked_by: str | None
    player_id: str
    amount: int | None


@dataclass(frozen=True, slots=True)
class DraftState:
    draft_id: str
    draft_type: str
    status: str
    num_teams: int
    rounds: int
    budget: int | None
    picks: tuple[DraftPick, ...]
    # Sleeper's live "who's on the block right now" state, from the draft
    # object's `metadata` (distinct from `settings`). Both are None outside
    # an active nomination -- e.g. pre-draft, or between sales.
    nominated_player_id: str | None = None
    current_bid: int | None = None
    # Maps roster_id -> your seat (1-indexed pick position in round 1), when
    # the provider exposes the full pick order before anyone has picked.
    # ESPN does (its round-1 slots carry a real teamId even pre-draft,
    # marked unpicked via playerId: -1); Sleeper's real-league draft feed
    # does not, so this stays None there and callers fall back to reading a
    # roster's seat off its own first actual pick (see
    # ffdo.engine.snake_plan._your_draft_slot). Sleeper MOCK drafts have
    # their own separate, pre-existing signal for this
    # (draft_raw["draft_order"] / ["slot_to_roster_id"], resolved by
    # ffdo.ingest.mock_draft) and do not need this field either.
    draft_order: Mapping[int, int] | None = None

    def drafted_player_ids(self) -> frozenset[str]:
        return frozenset(p.player_id for p in self.picks)

    def spent_by_roster(self) -> dict[int, int]:
        out: dict[int, int] = {}
        for p in self.picks:
            if p.roster_id is None or p.amount is None:
                continue
            out[p.roster_id] = out.get(p.roster_id, 0) + p.amount
        return out


@dataclass(frozen=True, slots=True)
class PastSale:
    """One player sold in a finished auction."""
    position: str
    amount: int
    # That season's ADP, or None if he wasn't ranked.
    adp: float | None


@dataclass(frozen=True, slots=True)
class PastAuction:
    """What a league paid for its QBs, RBs, WRs and TEs in one past season."""
    season: int
    num_teams: int
    budget: int
    starting_slots: tuple[str, ...]
    sales: tuple[PastSale, ...]


@dataclass(frozen=True, slots=True)
class ValuedPlayer:
    profile: PlayerProfile
    projected_points: float
    adjusted_points: float
    vor: float
    tier: int
    adjustments: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class TeamProfile:
    roster_id: int
    display_name: str


@dataclass(frozen=True, slots=True)
class NflWeek:
    season: int
    week: int              # the upcoming / in-progress week (Sleeper's `week`, not `display_week`)
    season_type: str       # "pre" | "regular" | "post"
    complete: bool          # regular season over -> the view freezes values


@dataclass(frozen=True, slots=True)
class RosterEntry:
    roster_id: int
    team_name: str
    player_ids: tuple[str, ...]       # Sleeper player ids (ESPN ids crosswalked upstream)
    starter_ids: tuple[str, ...]
    wins: int
    losses: int
    ties: int
    points_for: float
    points_against: float
    reserve_ids: tuple[str, ...] = ()   # IR slot -- restricted, not waiver-droppable
    taxi_ids: tuple[str, ...] = ()      # Taxi Squad slot -- restricted, not waiver-droppable


@dataclass(frozen=True, slots=True)
class PowerRow:
    roster_id: int
    team_name: str
    is_you: bool
    value: float
    bench_value: float
    power_rank: int
    standings_rank: int

    @property
    def delta(self) -> int:
        return self.standings_rank - self.power_rank


@dataclass(frozen=True, slots=True)
class DraftPickAsset:
    season: int
    round: int
    projected_slot: int | None
    current_owner_roster_id: int
    original_roster_id: int
    via_team_name: str | None

    @property
    def label(self) -> str:
        if self.projected_slot is not None:
            return f"{self.round}.{self.projected_slot:02d}"
        return f"R{self.round}"


@dataclass(frozen=True, slots=True)
class WeeklyProjection:
    player_id: str
    season: int
    week: int
    stats: Mapping[str, float]


@dataclass(frozen=True, slots=True)
class PracticeReport:
    """A player's line on his team's official injury report."""
    practice: str | None      # "none", "limited" or "full"
    game_status: str | None   # "Questionable" and so on, once announced


@dataclass(frozen=True, slots=True)
class SlotDiff:
    slot_index: int                   # index into league.starting_slots (NOT roster_positions)
    slot_label: str                   # "RB", "FLEX", etc. -- starting_slots[slot_index]
    status: str                       # "match" | "suggested_swap" | "missed"
    current_player_id: str | None
    optimal_player_id: str | None
    delta: float                      # points gained by the whole change; 0.0 when status == "match"
    # Bringing `optimal_player_id` into this slot can push its starter to
    # another slot, and so on, until someone sits. Both are empty on a "match".
    moves: tuple[tuple[str, int], ...] = ()   # (starter who changes slot, slot_index he moves to)
    benched_player_id: str | None = None      # None when the change fills an empty slot


@dataclass(frozen=True, slots=True)
class Scratch:
    """A starter who is ruled out before his game."""
    player_id: str
    slot_label: str
    status: str                       # his injury status, such as "Out"
    replacement_id: str | None        # None when nobody on the bench can fill in
    moves: tuple[tuple[str, int], ...] = ()   # as in SlotDiff


@dataclass(frozen=True, slots=True)
class TradeEvaluation:
    side_a_value: float
    side_b_value: float
    differential: float          # side_a_value - side_b_value
    differential_pct: float | None   # None when either side's value is 0.0


@dataclass(frozen=True, slots=True)
class TradeTransaction:
    transaction_id: str
    season: int
    week: int
    roster_a_id: int
    roster_b_id: int
    roster_a_gets: list[str]
    roster_b_gets: list[str]
    picks_to_a: list[DraftPickAsset]
    picks_to_b: list[DraftPickAsset]
    traded_at_ms: int   # Sleeper's raw `created` epoch-millis timestamp


@dataclass(frozen=True, slots=True)
class WaiverClaim:
    transaction_id: str
    season: int
    week: int
    roster_id: int
    player_id: str
    bid_amount: float
    created_ms: int
    won: bool = True


@dataclass(frozen=True, slots=True)
class WaiverRecommendation:
    free_agent_id: str
    drop_player_id: str | None
    vor_gain: float
    # None for a non-FAAB (waiver-priority) league -- there's no budget to
    # bid a fraction of, but the add/drop recommendation itself is still
    # real VOR-based signal independent of the acquisition model.
    suggested_bid: float | None
