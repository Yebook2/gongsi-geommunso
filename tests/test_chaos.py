"""연결이 아무 때나 끊기는 상황을 여러 번 만들어, 어떤 순서로 고장 나도 지켜야 할 것들을 확인합니다."""
import random
from datetime import date

import pytest
from conftest import DAYS, Clock, LabDart, Market, ReaderLLM, company

from gongsi import config as c
from gongsi.agent import Agent
from gongsi.dart import DartError
from gongsi.kiwoom import KiwoomError
from gongsi.store import Store


class Shaky:
    """정해진 확률로 끊깁니다. 주문은 끊기기 전에 들어갔을 수도 있습니다."""

    def __init__(self, real, rnd, rate, error, late=()):
        self._real, self._rnd, self._rate, self._error, self._late = real, rnd, rate, error, late

    def __getattr__(self, name):
        got = getattr(self._real, name)
        if not callable(got):
            return got

        def call(*args, **kw):
            if self._rnd.random() < self._rate:
                if name in self._late and self._rnd.random() < 0.5:
                    got(*args, **kw)
                raise self._error(f"{name} 끊김")
            return got(*args, **kw)
        return call


@pytest.mark.parametrize("seed", range(25))
def test_random_failures(seed):
    rnd = random.Random(seed)
    clock, lab, market = Clock("20270215 08:20"), LabDart(), Market(Clock("20270215 08:20"))
    market.clock = clock
    for i, d in enumerate(("20270212", "20270212", "20270215", "20270216", "20270217", "20270218")):
        company(lab, f"{i + 1:08d}", d, kept=rnd.choice((1.0, 1.0, 0.3)))
    store, rate = Store(":memory:"), rnd.choice((0.02, 0.1, 0.3))
    broker = Shaky(market, rnd, rate, KiwoomError, late=("order", "cancel"))
    dart = Shaky(lab, rnd, rate, DartError)
    agent = Agent(dart, broker, ReaderLLM(), store, clock, clock.sleep)
    ready, bought, crash = False, {}, {}
    for day in DAYS:
        for code in list(market.held):               # 아침마다 주가가 움직입니다
            market.price[code] = int(market.price.get(code, 10000) * rnd.choice((0.85, 0.97, 1.0, 1.03, 1.1)))
        clock.to(f"{day} 08:20")
        while clock().strftime("%Y%m%d %H:%M") < f"{day} 15:29":
            if rnd.random() < 0.01:                  # 프로그램이 꺼졌다 켜집니다
                agent, ready = Agent(dart, broker, ReaderLLM(), store, clock, clock.sleep), False
            before = len(market.sent)
            try:
                if not ready:
                    agent.recover()
                    ready = True
                agent.step()
                clock.sleep(120)
            except (KiwoomError, DartError):
                ready = False
                clock.sleep(20)
            for side, code, qty in market.sent[before:]:
                if side == "buy":
                    bought.setdefault(code, []).append((day, qty, market.account()["asset"]))
            assert market.money >= 0
            assert all(q >= 0 for q, _ in market.held.values())
        for code, (q, cost) in market.held.items():
            if q and market.price.get(code, 10000) / cost - 1 <= c.STOP_LOSS:
                crash[code] = day                    # 하루가 끝났는데 손절이 안 된 종목
    assert not crash, crash
    for code, orders in bought.items():
        asset = max(a for _, _, a in orders)
        assert len({d for d, _, _ in orders}) == 1, (code, orders)
        assert sum(q for _, q, _ in orders) * 10000 <= asset * 0.25 * 1.01, (code, orders)
        assert code in {p["code"] for p in store.all("SELECT code FROM positions")}, code
        first = DAYS.index(orders[0][0])
        if first + 4 < len(DAYS):
            assert not market.held[code][0], f"{code}를 5거래일이 지나도 못 팔았습니다"
    broken = {f"{int(r['corp_code']):06d}" for r in lab.rows if "결과보고서" in r["report_nm"]
              and "\n30.00\n" in lab.docs[r["rcept_no"]]}
    assert not broken & set(bought)                  # 약속을 못 지킨 회사는 한 번도 사지 않습니다
    assert date(2027, 2, 25) == clock().date()
