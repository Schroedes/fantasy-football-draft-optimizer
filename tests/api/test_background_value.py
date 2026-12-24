import threading

from ffdo.api.background_value import BackgroundValue


def _value(load, clock=lambda: 0.0):
    return BackgroundValue(load, "test", ttl_seconds=100, retry_seconds=10, clock=clock)


def test_a_quick_load_is_there_at_once_and_kept():
    calls = []
    value = _value(lambda: calls.append(1) or "loaded")
    assert [value.get(wait=5), value.get(wait=5)] == ["loaded", "loaded"]
    assert len(calls) == 1


def test_a_slow_load_does_not_hold_up_the_caller_or_start_twice():
    release, calls = threading.Event(), []

    def load():
        calls.append(1)
        release.wait(5)
        return "loaded"

    value = _value(load)
    assert value.get(wait=0) is None
    assert value.get(wait=0) is None
    release.set()
    assert value.get(wait=5) == "loaded"
    assert len(calls) == 1


def test_a_failure_waits_before_trying_again():
    now, calls = [0.0], []

    def load():
        calls.append(1)
        raise ZeroDivisionError

    value = _value(load, clock=lambda: now[0])
    assert value.get(wait=5) is None
    assert value.get(wait=5) is None
    assert len(calls) == 1
    now[0] = 11.0
    value.get(wait=5)
    assert len(calls) == 2


def test_a_refresh_returns_the_old_value_without_waiting():
    now, release, results = [0.0], threading.Event(), iter(["old", "new"])

    def load():
        result = next(results)
        if result == "new":
            release.wait(5)
        return result

    value = _value(load, clock=lambda: now[0])
    assert value.get(wait=5) == "old"
    value._done.wait(5)  # the value is there a moment before the load has ended
    now[0] = 101.0
    assert value.get(wait=5) == "old"
    release.set()
    value._done.wait(5)
    assert value.get(wait=0) == "new"
