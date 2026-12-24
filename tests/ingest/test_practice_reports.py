from ffdo.domain.models import PlayerProfile, PracticeReport
from ffdo.ingest.practice_reports import parse

HEADER = "season,game_type,team,week,position,full_name,report_status,practice_status\n"


def _profile(first, last, position, team):
    return PlayerProfile("x", first, last, position, team, 25, 3, "Questionable", True)


def test_players_are_matched_by_name_position_and_team():
    profiles = {"1": _profile("Ollie", "Gordon II", "RB", "MIA"),
                "2": _profile("Ja'Kobi", "Lane", "WR", "LAR"),
                "3": _profile("Josh", "Allen", "QB", "BUF")}
    found = parse(
        HEADER
        + "2026,REG,MIA,16,RB,Ollie Gordon,Questionable,Limited Participation in Practice\n"
        + "2026,REG,LA,16,WR,Ja'Kobi Lane,,Did Not Participate In Practice\n"
        + "2026,REG,JAX,16,LB,Josh Allen,Out,Did Not Participate In Practice\n"
        + "2026,REG,BUF,15,QB,Josh Allen,,Full Participation in Practice\n",
        16, profiles)
    assert found == {"1": PracticeReport("limited", "Questionable"),
                     "2": PracticeReport("none", None)}
