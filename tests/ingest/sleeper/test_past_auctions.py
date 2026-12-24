import httpx
import pytest

from ffdo.ingest.client import PROJECTIONS, V1
from ffdo.ingest.sleeper import past_auctions

SLOTS = ["QB", "RB", "WR", "TE", "K", "BN"]


def _pick(player_id, amount, position="RB", keeper=None):
    return {"player_id": player_id, "is_keeper": keeper,
            "metadata": {"amount": amount, "position": position}}


def _season(year, previous, picks, *, draft_type="auction", status="complete",
            adp_ids="abcdefghijkl"):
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
        answer = self.responses[url.split("?")[0]]
        return answer(url) if callable(answer) else answer


def _half_ppr(market):
    return {pid: m.adp["half_ppr"] for pid, m in market.items()}


def _read(client, **kwargs):
    return past_auctions.read(client, "L2026", adp_means=_half_ppr, **kwargs)


THIS_YEAR = _season(2026, "L2025", [], status="pre_draft")
# Twelve sales for $98 of the two teams' $100.
FULL = [_pick("a", "50"), _pick("b", "38", "QB"), *(_pick(p, "1", "WR") for p in "cdefghijkl")]


def test_reads_what_the_room_paid_with_that_seasons_adp():
    [past] = _read(_Client(THIS_YEAR, _season(2025, None, FULL)))
    assert (past.season, past.num_teams, past.budget) == (2025, 2, 50)
    assert past.starting_slots == ("QB", "RB", "WR", "TE", "K")
    assert [(s.position, s.amount, s.adp) for s in past.sales[:3]] == [
        ("RB", 50, 10.0), ("QB", 38, 11.0), ("WR", 1, 12.0)]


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
    assert len(past.sales) == len(FULL)


def test_a_season_that_left_its_money_unspent_is_skipped():
    client = _Client(THIS_YEAR, _season(2025, None, [_pick("a", "36"), *FULL[1:]]))
    assert _read(client) == []


def test_a_season_whose_adp_is_mostly_missing_is_skipped():
    past = _season(2025, None, FULL, adp_ids="abcde")
    assert _read(_Client(THIS_YEAR, past)) == []


def test_a_sold_player_without_adp_is_kept_without_one():
    picks = [*FULL, _pick("x", "1", "WR")]
    [past] = _read(_Client(THIS_YEAR, _season(2025, None, picks)))
    assert past.sales[-1].adp is None


def test_a_season_that_kept_most_of_its_players_is_skipped():
    kept = [_pick(p, "1", "WR", keeper=True) for p in "cdefghijkl"]
    assert _read(_Client(THIS_YEAR, _season(2025, None, [*FULL[:2], *kept]))) == []


def _not_found(url):
    request = httpx.Request("GET", url)
    raise httpx.HTTPStatusError("404", request=request, response=httpx.Response(404, request=request))


@pytest.mark.parametrize("answer", [None, {}, {"type": "auction", "status": "complete"}, _not_found])
def test_one_unreadable_season_does_not_cost_the_others(answer):
    client = _Client(THIS_YEAR, _season(2025, "L2024", FULL), _season(2024, "L2023", FULL),
                     _season(2023, None, FULL))
    client.responses[f"{V1}/draft/D2024"] = answer
    assert [p.season for p in _read(client)] == [2025, 2023]


def test_an_outage_is_raised_so_it_can_be_tried_again():
    def down(url):
        raise RuntimeError("GET failed after 4 attempts")
    client = _Client(THIS_YEAR, _season(2025, None, FULL))
    client.responses[f"{V1}/draft/D2025"] = down
    with pytest.raises(RuntimeError):
        _read(client)
