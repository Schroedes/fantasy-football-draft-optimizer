import httpx
import pytest

from ffdo.ingest import rosteraudit

_PLAYERS = {
    **{str(n): {"sf": 1000 - n, "1qb": n} for n in range(300)},
    "attribution": "Values by RosterAudit.com", "attribution_url": "https://rosteraudit.com",
}
_PICKS = {
    "picks": [{"id": "1", "pick_season": "2027", "pick_round": "1", "pick_slot": "early",
               "val_sf": "4793", "val_1qb": "4000", "label": "2027 Early 1st"}],
    "attribution": "Values by RosterAudit.com",
}


def test_parse_keeps_both_lineup_types_apart_and_drops_the_attribution_rows():
    feed = rosteraudit.parse(_PLAYERS, _PICKS)
    assert len(feed.superflex) == len(feed.one_qb) == 300
    assert (feed.superflex["10"], feed.one_qb["10"]) == (990.0, 10.0)
    assert feed.superflex_picks == {(2027, 1, "early"): 4793.0}
    assert feed.one_qb_picks == {(2027, 1, "early"): 4000.0}


def test_parse_refuses_a_nearly_empty_feed():
    # Better to keep yesterday's values than to rank a handful of players.
    with pytest.raises(ValueError, match="only 1 players"):
        rosteraudit.parse({"1": {"sf": 1, "1qb": 1}}, _PICKS)


@pytest.mark.parametrize("te_premium, format_key", [(False, "sf_ppr"), (True, "sf_ppr_tep")])
def test_fetch_asks_for_the_right_list_and_says_who_is_asking(te_premium, format_key):
    asked = []

    def handler(request):
        asked.append(request)
        return httpx.Response(200, json=_PICKS if request.url.path.endswith("/picks") else _PLAYERS)

    rosteraudit.fetch(te_premium=te_premium, transport=httpx.MockTransport(handler))
    assert asked[0].url.params["format_key"] == format_key
    assert all(r.headers["user-agent"].startswith("ffdo") for r in asked)
