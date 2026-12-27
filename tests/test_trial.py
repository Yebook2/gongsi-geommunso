from conftest import Clock, Market

from gongsi.trial import trial


def go(start="20270215 10:00", fill=True, held=0):
    clock, text = Clock(start), []
    m = Market(clock)
    m.fill = fill
    if held:
        m.held["005930"] = (held, 10000)
    return m, trial(m, now=clock, sleep=clock.sleep, out=text.append), " ".join(text)


def test_round_trip():
    m, ok, _ = go()
    assert ok and m.sent == [("buy", "005930", 1), ("sell", "005930", 1)] and not m.account()["held"]


def test_keeps_shares_already_held():
    m, ok, _ = go(held=3)
    assert ok and m.held["005930"][0] == 3


def test_closed_market_sends_nothing():
    for start in ("20270214 10:00", "20270215 08:59", "20270215 15:16"):
        m, ok, _ = go(start)
        assert not ok and not m.sent


def test_unfilled_buy_is_cancelled():
    m, ok, text = go(fill=False)
    assert not ok and len(m.sent) == 1 and not m.open and "취소" in text
