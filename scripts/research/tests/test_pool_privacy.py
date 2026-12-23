"""The league search must never write down who anyone is."""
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


def test_nothing_personal_on_disk():
    files = sorted(crawl.POOL.glob("*.json.gz"))[::25]
    for f in files:
        o = crawl.read(f.name[:-8])
        assert set(o) <= {"league", "weekly", "drafts", "matchups", "tx"}
        assert not set(PERSONAL) & (set(o["league"]) | {k for d in o["drafts"] for k in d})
