from datetime import date

from conftest import Clock, LabDart, Market, ReaderLLM, company

from gongsi.agent import Agent
from gongsi.store import Store


def setup(n=1, start="20270215 08:30"):
    clock, lab = Clock(start), LabDart()
    for i in range(n):
        company(lab, f"{i + 1:08d}", "20270212")
    m = Market(clock)
    return clock, lab, m, Agent(lab, m, ReaderLLM(), Store(":memory:"), clock, clock.sleep)


def day(agent, clock, d, times=("08:30", "09:00", "10:00", "15:12", "15:14")):
    for t in times:
        clock.to(f"{d} {t}")
        agent.step()


def test_buy_hold_sell():
    clock, lab, m, a = setup()
    day(a, clock, "20270215")
    assert m.sent == [("buy", "000001", 250)]            # 1천만 원의 25%, 1만 원짜리 250주
    for d in ("20270216", "20270217", "20270218"):
        day(a, clock, d)
    assert len(m.sent) == 1
    day(a, clock, "20270219")                            # 매수일 포함 5거래일째
    assert m.sent[-1] == ("sell", "000001", 250)
    assert a.store.positions() == []


def test_stop_loss():
    clock, lab, m, a = setup()
    day(a, clock, "20270215")
    m.price["000001"] = 9001
    day(a, clock, "20270216", ("09:01",))
    assert len(m.sent) == 1
    m.price["000001"] = 9000
    day(a, clock, "20270216", ("09:02",))
    assert m.sent[-1] == ("sell", "000001", 250)


def test_total_weight_and_no_duplicate():
    clock, lab, m, a = setup(6)
    day(a, clock, "20270215")
    day(a, clock, "20270215", ("09:10",))
    buys = [s for s in m.sent if s[0] == "buy"]
    assert len({b[1] for b in buys}) == len(buys)
    assert m.money >= 0 and sum(b[2] for b in buys) * 10000 <= 10_000_000


def test_unfilled_order_is_cancelled():
    clock, lab, m, a = setup()
    m.fill = False
    day(a, clock, "20270215", ("08:30", "09:00"))
    assert m.open == [] and len(m.sent) == 2             # 한 번 더 내 보고 포기합니다
    assert a.store.positions() == []


def test_late_start_does_not_buy():
    clock, lab, m, a = setup()
    day(a, clock, "20270215", ("09:40", "10:00"))
    assert m.sent == []


def test_stop_file(tmp_path):
    clock, lab, m, a = setup()
    a.stop_file = tmp_path / "STOP"
    a.stop_file.touch()
    day(a, clock, "20270215")
    assert m.sent == []


def test_bad_filing_sells():
    clock, lab, m, a = setup()
    day(a, clock, "20270215")
    lab.add("00000001", date(2027, 2, 16), "주요사항보고서(유상증자결정)", "")
    day(a, clock, "20270216", ("09:30", "09:31"))
    assert m.sent[-1][0] == "sell"


def test_loss_limits():
    clock, lab, m, a = setup(4)
    day(a, clock, "20270215")
    for code in m.held:
        m.price[code] = 9300                             # 손절 전이지만 계좌 손실은 6%를 넘습니다
    day(a, clock, "20270216", ("09:01",))
    assert a.store.get("halved")
    assert [s[2] for s in m.sent if s[0] == "sell"] == [125, 125, 125, 124]
    assert "멈춥니다" in a.can_buy(m.account()["asset"] * .9)


def test_last_day(monkeypatch):
    monkeypatch.setenv("LIQUIDATE_ON", "20270216")
    clock, lab, m, a = setup()
    day(a, clock, "20270215")
    day(a, clock, "20270216")
    assert m.sent[-1][0] == "sell"


def test_restart_recovers_position():
    clock, lab, m, a = setup()
    a.prepare()
    m.held["000001"] = (100, 10000)
    m.held["999999"] = (5, 1000)                         # 사람이 산 종목
    m.open.append({"no": "7", "code": "000001", "qty": 50})
    a.store.run("UPDATE decisions SET bought=1")
    a.recover()
    assert [p["code"] for p in a.store.positions()] == ["000001"] and m.open == []


def test_holiday():
    clock, lab, m, a = setup(start="20270213 09:10")
    a.step()
    assert m.sent == [] and a.store.get("prepared") is None


def test_lost_connection_after_order():
    """주문은 들어갔는데 답을 못 받은 경우, 다시 사지 않고 기록을 되살립니다."""
    from gongsi.kiwoom import KiwoomError
    clock, lab, m, a = setup()
    real = m.order

    def cut(*args):
        real(*args)
        raise KiwoomError("연결 끊김")
    m.order = cut
    clock.to("20270215 08:30")
    a.step()
    clock.to("20270215 09:00")
    try:
        a.step()
    except KiwoomError:
        pass
    m.order = real
    a.recover()
    a.step()
    assert [s[0] for s in m.sent] == ["buy"]
    assert [p["code"] for p in a.store.positions()] == ["000001"]
