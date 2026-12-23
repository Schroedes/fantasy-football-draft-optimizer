"""The league search must never write down who anyone is."""
import gzip
import json

import crawl

SECRET = "SECRET"
PERSONAL = {"display_name": SECRET, "username": SECRET, "owner_id": SECRET, "user_id": SECRET, "co_owners": [SECRET], "avatar": SECRET, "name": SECRET, "last_message_text_map": SECRET,
            "last_author_display_name": SECRET, "creator": SECRET, "creators": [SECRET], "picked_by": SECRET, "draft_order": {SECRET: 1}}


def test_saved_league_has_no_personal_fields():
    x = {**PERSONAL, "league_id": "1", "season": "2025", "metadata": {"copy": SECRET, "team_name": SECRET}, "settings": {"type": 0, "note": SECRET}, "scoring_settings": {"rec": .5, "odd": SECRET}, "roster_positions": ["QB"]}
    out = crawl.slim_league(x)
    assert SECRET not in json.dumps(out) and out["league_id"] == "1" and out["rec"] == .5


def test_saved_details_have_no_personal_fields():
    d = {**PERSONAL, "draft_id": "9", "type": "auction", "metadata": {"scoring_type": "ppr", "name": SECRET}, "settings": {"budget": 200, "x": SECRET}}
    p = {**PERSONAL, "pick_no": 1, "player_id": "4034", "roster_id": 2, "metadata": {"amount": "55", "first_name": SECRET}}
    m = {**PERSONAL, "roster_id": 2, "players": ["4034"], "custom_points": SECRET}
    t = {**PERSONAL, "type": "waiver", "status": "failed", "roster_ids": [2], "adds": {"4034": 2}, "settings": {"waiver_bid": 7}, "metadata": {"notes": SECRET}}
    for kind, row in (("drafts", d), ("picks", p), ("matchups", m), ("tx", t)):
        assert SECRET not in json.dumps(crawl.slim(kind, [row])), kind
    assert crawl.slim("picks", [p])[0][5] == 55 and crawl.slim("tx", [t])[0]["bid"] == 7


def test_saved_trades_have_no_personal_fields():
    t = {**PERSONAL, "type": "trade", "status": "complete", "roster_ids": [1, 2], "adds": {"4034": 2}, "metadata": {"notes": SECRET}, "consenter_ids": [1, 2],
         "draft_picks": [{**PERSONAL, "season": "2027", "round": 1, "roster_id": 5, "previous_owner_id": 1, "owner_id": 2}]}
    out = crawl.slim_trades([t])
    assert SECRET not in json.dumps(out) and out[0]["picks"] == [[2027, 1, 5, 1, 2]]


def test_nothing_personal_on_disk():
    files = sorted(crawl.POOL.glob("*.json.gz"))[::25] + sorted(crawl.DYN.glob("*.json.gz"))[::25]
    for f in files:
        o = json.loads(gzip.decompress(f.read_bytes()))
        assert set(o) <= {"league", "weekly", "drafts", "matchups", "tx", "week1", "trades"}
        assert not set(PERSONAL) & (set(o["league"]) | {k for d in o["drafts"] for k in d})
