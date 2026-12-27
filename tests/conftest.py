import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gongsi.agent import KST  # noqa: E402
from gongsi.redteam import Lab, promise_text, result_text  # noqa: E402

DAYS = [f"202702{d:02d}" for d in (15, 16, 17, 18, 19, 22, 23, 24, 25)]
PAST = [(datetime(2027, 2, 12) - timedelta(days=i)).strftime("%Y%m%d") for i in range(0, 60)]
PAST = [d for d in PAST if datetime.strptime(d, "%Y%m%d").weekday() < 5]


class Clock:
    def __init__(self, text):
        self.t = datetime.strptime(text, "%Y%m%d %H:%M").replace(tzinfo=KST)

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += timedelta(seconds=s)

    def to(self, text):
        self.t = datetime.strptime(text, "%Y%m%d %H:%M").replace(tzinfo=KST)


class Market:
    """키움 모의투자 서버를 흉내 냅니다. 이름과 돌려주는 모양은 Kiwoom 클래스와 같습니다."""

    def __init__(self, clock, cash=10_000_000):
        self.clock, self.money = clock, cash
        self.price, self.held, self.open, self.caps = {}, {}, [], {}
        self.up, self.fill, self.sent = set(), True, []

    def daily(self, code, day):
        dates = sorted((d for d in PAST + DAYS if d <= min(day, f"{self.clock():%Y%m%d}")), reverse=True)
        sign = 1 if code in self.up else -1
        return [{"dt": d, "close": 10000 - sign * i * 50, "value": 5000} for i, d in enumerate(dates)]

    def info(self, code):
        return {"name": code, "price": self.price.get(code, 10000), "cap": self.caps.get(code, 3000)}

    def ask(self, code):
        return self.price.get(code, 10000)

    def account(self):
        held = {k: {"name": k, "qty": q, "cost": p, "price": self.price.get(k, 10000), "sellable": q}
                for k, (q, p) in self.held.items() if q}
        return {"asset": self.money + sum(h["qty"] * h["price"] for h in held.values()), "held": held}

    def cash(self):
        return self.money

    def unfilled(self):
        return list(self.open)

    def order(self, side, code, qty, price=None):
        no = f"{len(self.sent) + 1:07d}"
        self.sent.append((side, code, qty))
        if not self.fill:
            self.open.append({"no": no, "code": code, "qty": qty})
            return no
        p = price or self.price.get(code, 10000)
        q, cost = self.held.get(code, (0, 0))
        if side == "buy":
            self.held[code] = (q + qty, (q * cost + qty * p) / (q + qty))
            self.money -= qty * p
        else:
            self.held[code] = (q - qty, cost)
            self.money += qty * p
        return no

    def cancel(self, no, code):
        self.open = [o for o in self.open if o["no"] != no]


class LabDart(Lab):
    def new_buybacks(self, begin, end):
        return [r for r in self.list(begin, end) if "취득신탁계약체결결정" in r["report_nm"]]

    def conflicts(self, corp_code, end, days=175):
        return [r for r in self.list(end - timedelta(days=days), end, None, corp_code) if "유상증자" in r["report_nm"]]


class ReaderLLM:
    """원문을 정직하게 읽는 LLM 흉내. wrong을 켜면 숫자를 지어냅니다."""
    ready = True

    def __init__(self, wrong=False):
        self.wrong = wrong

    def ask_json(self, system, user):
        docs = dict(re.findall(r'<문서 접수번호="(\d+)">\n(.*?)\n</문서>', user, re.S))
        if "said_quote" in user:
            out = []
            for n, t in docs.items():
                said, bought = (re.search(p, t) for p in (r"약정 ([\d,]+)원", r"매입 완료 ([\d,]+)원"))
                out.append({"no": n, "said": int(said.group(1).replace(",", "")), "said_quote": said.group(0),
                            "bought": int(bought.group(1).replace(",", "")) * (3 if self.wrong else 1),
                            "bought_quote": bought.group(0)})
            return json.loads(json.dumps({"results": out}))
        if "objections" in user:
            return {"objections": [{"doc": n, "reason": "지어낸 이유", "quote": "원문에 없는 문장입니다"} for n in docs]}
        return {"buy": True}


TRUST = "주요사항보고서(자기주식취득신탁계약체결결정)"


def company(lab, corp, day, amount=7_000_000_000, kept=1.0, prior=True, odd=False):
    """예전 약속을 kept만큼 지킨 회사가 day에 새 공시를 낸 상황"""
    d = datetime.strptime(day, "%Y%m%d").date()
    if prior:
        old = d - timedelta(days=400)
        lab.add(corp, old, TRUST, promise_text(amount, old), amount)
        text = result_text(amount, int(amount * kept), old)
        if odd:                                          # 코드가 읽지 못하는 모양
            text = f"결과를 보고합니다. 약정 {amount:,}원 가운데 매입 완료 {int(amount * kept):,}원입니다."
        lab.add(corp, old + timedelta(days=200), "신탁계약해지결과보고서", text)
    return lab.add(corp, d, TRUST, promise_text(amount, d), amount)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for k in ("DRY_RUN", "LIQUIDATE_ON", "LLM_PROVIDER", "DART_KEY", "KIWOOM_MOCK_APPKEY", "KIWOOM_MOCK_SECRET", "LLM_API_KEY"):
        monkeypatch.delenv(k, raising=False)
