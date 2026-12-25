"""Pushing late-scratch alerts to the phone through Home Assistant."""

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from ffdo.api import app as app_mod
from ffdo.api import scratch_push
from ffdo.api.app import create_app
from ffdo.api.scratch_push import HomeAssistant, ScratchPush
from tests.api.test_lineup_endpoint import _scratch_extra, _seed
from tests.api.test_season_endpoint import _tracked

SUNDAY = datetime(2026, 11, 15, 17, 0, tzinfo=timezone.utc)
GAMES = [
    {"status": "pre_game", "date": "2026-11-15", "home": "CCC", "away": "AAA"},
    {"status": "pre_game", "date": "2026-11-16", "home": "BBB", "away": "DDD"},
]


def _scratch(pid="p_wr", team="CCC", **over):
    return {"player_id": pid, "name": "Will Receiver", "team": team, "slot_label": "WR",
            "status": "Out", "moves": [],
            "replacement": {"player_id": "p2", "name": "Ben Backup", "team": "AAA",
                            "points": 11.0}, **over}


class _Phone:
    """Home Assistant's REST API, with the given notify actions."""

    def __init__(self, *services):
        self.services = services or ("mobile_app_pixel",)
        self.sent = []       # (action, title, message)
        self.data = []
        self.down = False

    def __call__(self, request):
        assert request.headers["authorization"] == "Bearer secret"
        if self.down:
            return httpx.Response(502)
        if request.method == "GET":
            assert request.url == "http://supervisor/core/api/services"
            return httpx.Response(200, json=[
                {"domain": "light", "services": {"turn_on": {}}},
                {"domain": "notify", "services": {s: {} for s in self.services}}])
        body = json.loads(request.content)
        action = request.url.path.removeprefix("/core/api/services/")
        self.sent.append((action, body["title"], body["message"]))
        self.data.append(body.get("data"))
        return httpx.Response(200, json=[])


def _push(tmp_path, phone, scratches, *, games=GAMES, leagues=None, service=None):
    found = scratches if callable(scratches) else lambda league: scratches
    return ScratchPush(
        lambda: leagues or [_tracked()], lambda: (2026, 10, games), found,
        HomeAssistant("secret", service=service, transport=httpx.MockTransport(phone)),
        tmp_path / "ffdo.db")


def _alerts(phone):
    return [sent for sent in phone.sent if "alerts are on" not in sent[1]]


def test_a_scratch_on_game_day_reaches_the_phone_with_the_replacement(tmp_path):
    phone = _Phone()
    _push(tmp_path, phone, [_scratch()]).check(SUNDAY)
    assert _alerts(phone) == [(
        "notify/mobile_app_pixel", "Test League: Will Receiver is out",
        "Start Ben Backup (AAA, 11.0 pts projected) at WR.")]
    assert phone.data[-1]["clickAction"] == phone.data[-1]["url"] == (
        "https://sleeper.com/leagues/L1")


def test_the_same_scratch_is_pushed_once_even_after_a_restart(tmp_path):
    phone = _Phone()
    for _ in range(2):
        push = _push(tmp_path, phone, [_scratch()])
        push.check(SUNDAY)
        push.check(SUNDAY)
    assert len(_alerts(phone)) == 1


def test_a_second_scratch_later_that_day_is_pushed_on_its_own(tmp_path):
    phone, scratches = _Phone(), [_scratch()]
    push = _push(tmp_path, phone, lambda league: scratches)
    push.check(SUNDAY)
    scratches.append(_scratch("p_qb", "AAA", name="Quinn Back", replacement=None,
                              slot_label="QB"))
    push.check(SUNDAY)
    assert _alerts(phone)[1:] == [(
        "notify/mobile_app_pixel", "Test League: Quinn Back is out",
        "Nobody on your bench can fill QB.")]


def test_several_scratches_in_one_league_share_a_notification(tmp_path):
    phone = _Phone()
    _push(tmp_path, phone, [_scratch(), _scratch(
        "p_te", name="Tim End", slot_label="TE",
        moves=[{"player_id": "p_x", "name": "Max Flex", "to_slot": "TE"}])]).check(SUNDAY)
    assert _alerts(phone) == [(
        "notify/mobile_app_pixel", "Test League: 2 starters are ruled out",
        "Will Receiver is out. Start Ben Backup (AAA, 11.0 pts projected) at WR.\n"
        "Tim End is out. Start Ben Backup (AAA, 11.0 pts projected) "
        "and move Max Flex to TE.")]


def test_a_starter_who_plays_another_day_waits_for_that_day(tmp_path):
    phone = _Phone()
    push = _push(tmp_path, phone, [_scratch("p_rb", "BBB")])
    push.check(SUNDAY)
    assert _alerts(phone) == []
    push.check(SUNDAY.replace(day=16))
    assert len(_alerts(phone)) == 1


@pytest.mark.parametrize("now", [
    SUNDAY.replace(hour=5),    # just after midnight in the east
    SUNDAY.replace(day=14),    # no game that day
])
def test_nothing_is_looked_up_outside_game_day(tmp_path, now):
    def never(league):
        raise AssertionError("looked up a lineup")
    _push(tmp_path, _Phone(), never).check(now)


def test_a_night_game_still_counts_after_midnight_utc(tmp_path):
    phone = _Phone()
    _push(tmp_path, phone, [_scratch()]).check(datetime(2026, 11, 16, 1, tzinfo=timezone.utc))
    assert len(_alerts(phone)) == 1


def test_a_failed_push_is_tried_again(tmp_path):
    phone = _Phone()
    push = _push(tmp_path, phone, [_scratch()])
    phone.down = True
    with pytest.raises(httpx.HTTPError):
        push.check(SUNDAY)
    phone.down = False
    push.check(SUNDAY)
    assert len(_alerts(phone)) == 1


def test_one_league_failing_does_not_stop_the_others(tmp_path):
    def scratches(league):
        if league.league_key == "bad":
            raise RuntimeError("provider down")
        return [_scratch()]
    phone = _Phone()
    _push(tmp_path, phone, scratches,
          leagues=[_tracked(league_key="bad"), _tracked()]).check(SUNDAY)
    assert len(_alerts(phone)) == 1


def test_mock_unfinished_and_old_leagues_are_left_out(tmp_path):
    phone = _Phone()
    _push(tmp_path, phone, [_scratch()], leagues=[
        _tracked(is_mock=True), _tracked(draft_status="pre_draft"),
        _tracked(season=2025), _tracked(roster_id=None)]).check(SUNDAY)
    assert _alerts(phone) == []


def test_it_says_hello_once_so_you_know_it_works(tmp_path):
    phone = _Phone()
    for _ in range(2):
        _push(tmp_path, phone, []).check(SUNDAY.replace(day=14))
    assert [(action, title) for action, title, _ in phone.sent] == [
        ("notify/mobile_app_pixel", "Late-scratch alerts are on")]


def test_with_several_phones_it_asks_which_one_inside_home_assistant(tmp_path):
    """Guessing could push to someone else's phone."""
    phone = _Phone("mobile_app_pixel", "mobile_app_ipad", "notify")
    for _ in range(2):
        _push(tmp_path, phone, [_scratch()]).check(SUNDAY)
    (action, title, message), = phone.sent
    assert action == "persistent_notification/create"
    assert "mobile_app_ipad, mobile_app_pixel" in message


@pytest.mark.parametrize("service", ["mobile_app_ipad", "notify.mobile_app_ipad"])
def test_the_chosen_phone_is_used(tmp_path, service):
    phone = _Phone("mobile_app_pixel", "mobile_app_ipad")
    _push(tmp_path, phone, [_scratch()], service=service).check(SUNDAY)
    assert {action for action, *_ in phone.sent} == {"notify/mobile_app_ipad"}


def test_an_espn_alert_opens_the_espn_team(tmp_path):
    phone = _Phone()
    _push(tmp_path, phone, [_scratch()], leagues=[_tracked(
        league_key="espn:77:2026", provider="espn", provider_league_id="77",
        roster_id=4)]).check(SUNDAY)
    assert phone.data[-1]["url"] == (
        "https://fantasy.espn.com/football/team?leagueId=77&teamId=4&seasonId=2026")


# -- in the running app --

def test_the_app_only_pushes_inside_home_assistant(monkeypatch):
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    started = []
    monkeypatch.setattr(scratch_push.ScratchPush, "start", lambda self: started.append(self))
    with TestClient(create_app()):
        pass
    assert started == []


def test_the_app_finds_scratches_without_noting_that_you_saw_the_advice(monkeypatch, tmp_path):
    _seed(monkeypatch, tmp_path, _tracked(), extra=_scratch_extra())
    monkeypatch.setenv("SUPERVISOR_TOKEN", "secret")
    started = []
    monkeypatch.setattr(scratch_push.ScratchPush, "start", lambda self: started.append(self))
    phone = _Phone()
    with TestClient(create_app()):
        push, = started
        push._home = HomeAssistant("secret", transport=httpx.MockTransport(phone))
        push._path = tmp_path / "ffdo.db"
        push.check(SUNDAY)
    assert [title for _, title, _ in _alerts(phone)] == ["Test League: W R is out"]
    assert app_mod._LINEUP_LEDGER.get("sleeper:L1:2026", 2026, 10) is None


# -- never flooding the phone --

def _no_answer(phone):
    """Delivers what it is sent, but the answer gets lost on the way back."""
    def handler(request):
        response = phone(request)
        if request.method == "POST":
            raise httpx.ReadTimeout("no answer", request=request)
        return response
    return handler


def _afternoon(push):
    for minute in range(0, 240, 5):
        push.check(SUNDAY + timedelta(minutes=minute))


def test_an_alert_whose_answer_never_arrives_is_sent_three_times_at_most(tmp_path):
    phone = _Phone()
    _afternoon(_push(tmp_path, _no_answer(phone), [_scratch()]))
    assert len(_alerts(phone)) == 3
    assert len(phone.sent) == 6   # the hello too
    # Restarting the app does not start the count again.
    _afternoon(_push(tmp_path, _no_answer(phone), [_scratch()]))
    assert len(phone.sent) == 6


def test_an_alert_that_cannot_be_saved_as_sent_goes_out_once(tmp_path, monkeypatch):
    def broken(*args):
        raise sqlite3.OperationalError("disk is full")
    phone = _Phone()
    push = _push(tmp_path, phone, [_scratch()])
    monkeypatch.setattr(push, "_connect", broken)
    _afternoon(push)
    assert len(_alerts(phone)) == 1
    assert len(phone.sent) == 2


def test_the_choose_a_phone_message_is_limited_too(tmp_path):
    phone = _Phone("mobile_app_pixel", "mobile_app_ipad")
    _afternoon(_push(tmp_path, _no_answer(phone), [_scratch()]))
    assert len(phone.sent) == 3


def test_an_outage_does_not_use_up_the_tries(tmp_path):
    phone = _Phone()
    push = _push(tmp_path, phone, [_scratch()])
    phone.down = True
    for minute in range(0, 60, 5):
        with pytest.raises(httpx.HTTPError):
            push.check(SUNDAY + timedelta(minutes=minute))
    phone.down = False
    push.check(SUNDAY + timedelta(hours=1))
    assert len(_alerts(phone)) == 1


def test_a_lost_answer_in_one_league_does_not_stop_the_others(tmp_path):
    phone = _Phone()
    _push(tmp_path, _no_answer(phone), [_scratch()], leagues=[
        _tracked(name="One"), _tracked(league_key="two", name="Two")]).check(SUNDAY)
    assert [title.split(":")[0] for _, title, _ in _alerts(phone)] == ["One", "Two"]


def test_a_starter_without_a_projection_is_not_called_ruled_out(tmp_path):
    phone, scratches = _Phone(), [_scratch(status="Unprojected")]
    _push(tmp_path, phone, scratches).check(SUNDAY)
    assert _alerts(phone)[0][1] == (
        "Test League: Will Receiver has no projection today and may not play")


def test_several_starters_with_one_unprojected_may_not_play(tmp_path):
    phone = _Phone()
    _push(tmp_path, phone, [_scratch(status="Unprojected"),
                            _scratch("p_te", name="Tim End")]).check(SUNDAY)
    assert _alerts(phone)[0][1] == "Test League: 2 starters may not play"
