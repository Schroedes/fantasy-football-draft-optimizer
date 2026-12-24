import pytest

from ffdo.ingest.client import PROJECTIONS, V1
from ffdo.ingest.sleeper import past_auctions

SLOTS = ["QB", "RB", "WR", "TE", "K", "BN"]


def _pick(player_id, amount, position="RB", keeper=None):
    return {"player_id": player_id, "is_keeper": keeper,
            "metadata": {"amount": amount, "position": position}}


def _season(year, previous, picks, *, draft_type="auction", status="complete",
            adp_ids=("a", "b")):
    """One past season of a two-team, $50 league, as Sleeper answers for it."""
    return {
        f"{V1}/league/L{year}": {
            "league_id": f"L{year}", "season": str(year), "previous_league_id": previous,
            "draft_id": f"D{year}", "roster_positions": SLOTS,
            "settings": {"num_teams": 2}},
        f"{V1}/draft/D{year}": {
            "draft_id": f"D{year}", "type": draft_type, "status": status,
            "settings": {"teams": 2, "budget": 50}},
        f"{V1}/draft/D{year}/picks": picks,
        f"{PROJECTIONS}/{year}": [
            {"player_id": pid, "last_modified": 4_000_000_000_000,
             "stats": {"adp_half_ppr": 10.0 + i}} for i, pid in enumerate(adp_ids)],
    }


class _Client:
    def __init__(self, *seasons):
        self.responses = {url: body for season in seasons for url, body in season.items()}
        self.calls = []

    def get_json(self, url):
        self.calls.append(url)
        return self.responses[url.split("?")[0]]


def _half_ppr(market):
    return {pid: m.adp["half_ppr"] for pid, m in market.items()}


def _read(client, **kwargs):
    return past_auctions.read(client, "L2026", adp_means=_half_ppr, **kwargs)


THIS_YEAR = _season(2026, "L2025", [], status="pre_draft")
FULL = [_pick("a", "60"), _pick("b", "38", "QB")]


def test_reads_what_the_room_paid_with_that_seasons_adp():
    [past] = _read(_Client(THIS_YEAR, _season(2025, None, FULL)))
    assert (past.season, past.num_teams, past.budget) == (2025, 2, 50)
    assert past.starting_slots == ("QB", "RB", "WR", "TE", "K")
    assert [(s.position, s.amount, s.adp) for s in past.sales] == [
        ("RB", 60, 10.0), ("QB", 38, 11.0)]


def test_this_seasons_own_auction_is_never_its_own_history():
    assert _read(_Client(_season(2026, None, FULL))) == []


def test_follows_the_league_back_and_stops_at_the_limit():
    client = _Client(THIS_YEAR, _season(2025, "L2024", FULL), _season(2024, "L2023", FULL))
    assert [p.season for p in _read(client, max_seasons=2)] == [2025, 2024]


@pytest.mark.parametrize("end", [None, "", "0"])
def test_the_first_season_ends_the_walk(end):
    assert len(_read(_Client(THIS_YEAR, _season(2025, end, FULL)))) == 1


def test_a_snake_or_unfinished_season_is_skipped_but_not_the_ones_before_it():
    client = _Client(THIS_YEAR, _season(2025, "L2024", FULL, draft_type="snake"),
                     _season(2024, "L2023", FULL, status="drafting"),
                     _season(2023, None, FULL))
    assert [p.season for p in _read(client)] == [2023]
    assert not any(f"{PROJECTIONS}/2025" in url for url in client.calls)


def test_keepers_kickers_and_defenses_are_not_room_prices():
    picks = [*FULL, _pick("a", "9", keeper=True), _pick("k", "1", "K"),
             _pick("CHI", "1", "DEF"), _pick("b", None)]
    [past] = _read(_Client(THIS_YEAR, _season(2025, None, picks)))
    assert len(past.sales) == 2


def test_a_season_that_left_its_money_unspent_is_skipped():
    client = _Client(THIS_YEAR, _season(2025, None, [_pick("a", "60"), _pick("b", "24")]))
    assert _read(client) == []


def test_a_season_whose_adp_is_mostly_missing_is_skipped():
    picks = [_pick("a", "60"), _pick("x", "20"), _pick("y", "18")]
    assert _read(_Client(THIS_YEAR, _season(2025, None, picks))) == []


def test_a_sold_player_without_adp_is_kept_without_one():
    picks = [*FULL, _pick("x", "1", "WR")]
    [past] = _read(_Client(THIS_YEAR, _season(2025, None, picks)))
    assert past.sales[2].adp is None
