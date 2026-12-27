"""장이 열리면 사고, 지켜보다가, 정한 때에 파는 부분"""
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import config as c
from . import results
from .config import KST
from .dart import DartError, clean_name, find
from .kiwoom import KiwoomError
from .review import review

CLOCK_STOCK = "005930"      # 거래일을 세는 데 쓰는 종목(거의 멈추지 않는 종목)


class Agent:
    def __init__(self, dart, kiwoom, llm, store, now=None, sleep=time.sleep, stop_file="STOP"):
        self.dart, self.kiwoom, self.llm, self.store = dart, kiwoom, llm, store
        self.now = now or (lambda: datetime.now(KST))
        self.sleep = sleep
        self.stop_file = Path(stop_file)
        self.last_filing_check = None
        self.failed = {}              # 같은 오류를 20초마다 되풀이해 적지 않으려고 기억합니다

    def log(self, text):
        text = c.redact(text)
        at = self.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{at}] {text}", flush=True)
        self.store.run("INSERT INTO log VALUES(?,?)", at, text)

    @property
    def today(self):
        return self.now().strftime("%Y%m%d")

    # ---- 거래일 ----
    def trading_days(self):
        return [b["dt"] for b in self.kiwoom.daily(CLOCK_STOCK, self.today)]

    # ---- 장 시작 전: 공시 확인 ----
    def prepare(self):
        """직전 거래일부터 어제까지 나온 자사주 공시를 확인합니다. 오늘 나온 공시는 내일 봅니다."""
        prev = next((d for d in self.trading_days() if d < self.today), None)
        if not prev:
            raise KiwoomError("직전 거래일을 찾지 못했습니다")
        begin = datetime.strptime(prev, "%Y%m%d").date()
        end = self.now().date() - timedelta(days=1)
        rows = [r for r in self.dart.new_buybacks(begin, end) if prev <= r["rcept_dt"] < self.today]
        self.log(f"{prev}부터 나온 자사주 공시 {len(rows)}건을 확인합니다")
        for r in rows:
            if self.now().strftime("%H:%M") >= "09:00":
                self.check_prices()          # 늦게 켜져 장중에 확인할 때도 손절은 계속합니다
            res = review(self.dart, self.kiwoom, self.llm, r, until=self.now().date())
            for _ in range(2):               # 연결이 잠깐 끊긴 것이라면 장이 열리기 전에 다시 봅니다
                if res["checks"][-1].name != "확인 실패" or self.now().strftime("%H:%M") >= "08:55":
                    break
                self.sleep(20)
                res = review(self.dart, self.kiwoom, self.llm, r, until=self.now().date())
            self.store.decision(self.today, res)
            last = next((x for x in res["checks"] if x.verdict in ("차단", "보류")), res["checks"][-1])
            verdict = f"매수 예정 {res['weight']:.1%}" if res["weight"] else f"사지 않음({last.detail})"
            self.log(f"{r['corp_name']}({r['stock_code']}): {verdict}")
        self.store.set("prepared", self.today)

    # ---- 손실 한도 ----
    def limits(self, asset):
        """새로 사도 되는지 확인합니다. 하루 기준 금액은 그날 처음 본 자산입니다."""
        if not asset:
            raise KiwoomError("계좌 자산을 읽지 못했습니다")
        if self.store.get("base") is None:
            self.store.set("base", asset)
        if self.store.get("day_base", [None])[0] != self.today:
            self.store.set("day_base", [self.today, asset])
        day = asset / self.store.get("day_base")[1] - 1
        total = asset / self.store.get("base") - 1
        return day, total

    def can_buy(self, asset):
        day, total = self.limits(asset)
        if self.stop_file.exists():
            return "STOP 파일이 있어 새로 사지 않습니다"
        if day <= c.DAY_LOSS_LIMIT:
            return f"오늘 손실 {day:.1%}로 매수를 멈춥니다"
        end = os.environ.get("LIQUIDATE_ON", "")
        if end and self.today >= end:
            return "마지막 날이라 새로 사지 않습니다"
        return None

    # ---- 매수 ----
    def open_buys(self):
        """후보마다 지정가 주문을 한꺼번에 내고 5분을 기다립니다. 덜 산 만큼만 한 번 더 냅니다."""
        plans = self.store.all("SELECT * FROM decisions WHERE day=? AND weight>0 AND bought=0 "
                               "ORDER BY weight DESC, ratio DESC", self.today)
        acct = self.kiwoom.account()
        stop = self.can_buy(acct["asset"]) if plans else None
        if stop:
            self.log(stop)
            plans = []
        picked, room = [], c.MAX_POSITIONS - len(acct["held"])
        for p in plans:
            if p["code"] in acct["held"] or p["code"] in [x["code"] for x in picked]:
                self.log(f"{p['name']}: 이미 가지고 있어 더 사지 않습니다")
            elif len(picked) >= room:
                self.log(f"{p['name']}: 보유 종목이 가득 차 사지 않습니다")
            else:
                budget = min(acct["asset"] * p["weight"], p["value"] * 1e6 * c.MAX_SHARE_OF_VALUE)
                picked.append({**p, "budget": budget / 2 if self.store.get("halved") else budget})
        again = picked
        for attempt in (1, 2):
            sent = [p for p in again if self.place(p, attempt)]
            left = self.wait_orders({p["code"] for p in sent}) if sent else set()
            again = [p for p in sent if p["code"] in left]
        held = self.kiwoom.account()["held"] if picked else {}
        for p in picked:
            mine = held.get(p["code"])
            if mine:
                self.record(p, self.today, mine)
                self.log(f"{p['name']} {mine['qty']}주 매수, 평균 {mine['cost']:,.0f}원")
            else:
                self.log(f"{p['name']}: 사지 못하고 넘어갑니다")
        self.store.set("opened", self.today)

    def place(self, p, attempt):
        """주문을 냈으면 True. 한 종목에서 오류가 나도 다른 종목은 계속 삽니다."""
        try:
            price = self.kiwoom.ask(p["code"])
            if not price:
                self.log(f"{p['name']}: 팔려는 주문이 없어 넘어갑니다")
                return False
            got = self.kiwoom.account()["held"].get(p["code"], {}).get("qty", 0) if attempt > 1 else 0
            qty = int(min(p["budget"] - got * price, self.kiwoom.cash() * 0.995) // price)
            if qty < 1:
                return False
            # 주문 직후 꺼져도 다시 사지 않도록 먼저 적어 둡니다
            self.store.run("UPDATE decisions SET bought=1 WHERE rcept_no=?", p["rcept_no"])
            self.kiwoom.order("buy", p["code"], qty, price)
            self.log(f"{p['name']} {qty}주를 {price:,.0f}원에 매수 주문({attempt}번째)")
        except KiwoomError as error:
            # 답을 못 받았어도 주문은 들어갔을 수 있어, 남은 주문과 잔고를 종목으로 확인합니다
            self.log(f"{p['name']} 매수 주문 오류: {error}")
        return True

    def record(self, p, day, mine):
        self.store.run("INSERT INTO positions(code,name,corp_code,rcept_no,entry_day,entry_price,qty) "
                       "VALUES(?,?,?,?,?,?,?)", p["code"], p["name"], p["corp_code"], p["rcept_no"], day,
                       mine["cost"], mine["qty"])

    def wait_orders(self, codes):
        """5분 기다려 남은 주문은 취소하고 그 종목을 돌려줍니다. 기다리는 동안에도 손절은 계속 봅니다."""
        end = self.now() + timedelta(seconds=c.ORDER_WAIT)
        while True:
            left = [o for o in self.kiwoom.unfilled() if o["code"] in codes]
            if not left:
                return set()
            if self.now() >= end:
                break
            self.check_prices()
            self.sleep(10)
        for o in left:
            try:
                self.kiwoom.cancel(o["no"], o["code"])
                self.log(f"{o['code']}: 5분 안에 체결되지 않은 주문을 취소했습니다")
            except KiwoomError as error:     # 취소하는 사이에 체결된 경우입니다
                self.log(f"{o['code']}: 취소하지 못했습니다({error})")
        return {o["code"] for o in left}

    # ---- 매도 ----
    def sell(self, pos, qty, reason, close=True):
        """팔 주문을 냅니다. 냈으면 True. 한 종목에서 오류가 나도 나머지는 계속 봅니다."""
        if any(o["code"] == pos["code"] for o in self.kiwoom.unfilled()):
            return False                 # 이미 나가 있는 주문이 있으면 두 번 내지 않습니다
        if close:                        # 답을 못 받아도 이어서 팔도록 이유를 먼저 적습니다
            self.store.run("UPDATE positions SET reason=? WHERE id=?", reason, pos["id"])
        try:
            self.kiwoom.order("sell", pos["code"], qty)
        except KiwoomError as error:
            if self.failed.get(pos["code"]) != str(error):
                self.failed[pos["code"]] = str(error)
                self.log(f"{pos['name']} 매도 주문 오류, 계속 다시 냅니다: {error}")
            return False
        self.failed.pop(pos["code"], None)
        self.log(f"{pos['name']} {qty}주 매도 주문: {reason}")
        return True

    def check_prices(self, days=None):
        """손절, 보유 기간, 마지막 날을 확인합니다."""
        acct = self.kiwoom.account()
        late = self.now().strftime("%H:%M") >= c.SELL_TIME
        end = os.environ.get("LIQUIDATE_ON", "")
        for pos in self.store.positions():
            mine = acct["held"].get(pos["code"])
            if not mine:                 # 다 팔렸습니다
                if pos["reason"]:
                    self.store.run("UPDATE positions SET open=0, exit_day=? WHERE id=?", self.today, pos["id"])
                    self.log(f"{pos['name']} 매도 완료({pos['reason']})")
                continue
            if not mine["price"] or not mine["sellable"] or not pos["entry_price"]:
                continue
            change = round(mine["price"] / pos["entry_price"] - 1, 6)
            self.store.run("UPDATE positions SET exit_price=?, qty=? WHERE id=?", mine["price"], mine["qty"], pos["id"])
            if change <= c.STOP_LOSS:
                self.sell(pos, mine["sellable"], f"손절 {change:+.1%}")
            elif pos["reason"]:          # 팔기로 했는데 남아 있으면 다시 냅니다
                self.sell(pos, mine["sellable"], pos["reason"])
            elif late and end and self.today >= end:
                self.sell(pos, mine["sellable"], "운용 마지막 날")
            elif late:
                days = days or self.trading_days()
                held = sum(pos["entry_day"] <= d <= self.today for d in days)
                if held >= c.HOLD_DAYS:
                    self.sell(pos, mine["sellable"], f"{held}거래일째 보유")
        return acct

    def check_total_loss(self, asset):
        _, total = self.limits(asset)
        if total <= c.TOTAL_LOSS_LIMIT and not self.store.get("halved"):
            self.store.set("halved", True)
            self.store.set("to_halve", [p["id"] for p in self.store.positions()])
            self.log(f"누적 손실 {total:.1%}로 보유 수량을 절반으로 줄입니다")
        todo = self.store.get("to_halve") or []
        if not todo:
            return
        held, left = self.kiwoom.account()["held"], []
        for pos in self.store.positions():
            mine = held.get(pos["code"])
            if pos["id"] in todo and mine and mine["sellable"] >= 2 and not pos["reason"]:
                if not self.sell(pos, mine["sellable"] // 2, "누적 손실 한도", close=False):
                    left.append(pos["id"])   # 못 판 종목만 다음에 다시 냅니다
        self.store.set("to_halve", left)

    def broken_promise(self, pos):
        """가지고 있는 회사가 약속을 어기는 공시를 냈는지 봅니다. 어겼으면 공시 이름을 돌려줍니다."""
        begin = datetime.strptime(pos["entry_day"], "%Y%m%d").date()
        rows = self.dart.list(begin, self.now().date(), None, pos["corp_code"])
        bad = find(rows, c.CONFLICT)
        if bad:
            return bad[0]["report_nm"].strip()
        for r in find(rows, c.RESULT):       # 거의 사지 않고 끝낸 약속
            got = results.read(clean_name(r), self.dart.document(r["rcept_no"]))
            if got and got[1] / got[0] < c.BLOCK_RATE:
                return f"{r['report_nm'].strip()}, 약속의 {got[1] / got[0]:.0%}만 매입"
        for r in find(rows, c.TERMINATE):
            # 예전 계약이 끝나서 해지하는 것은 괜찮고, 이번에 믿고 산 계약을 바로 해지하면 팝니다
            start = results.contract_start(self.dart.document(r["rcept_no"]))
            filed = datetime.strptime(pos["rcept_no"][:8], "%Y%m%d") - timedelta(days=7)
            if start is None or start >= f"{filed:%Y%m%d}":
                return r["report_nm"].strip()
        return None

    def check_filings(self):
        if self.last_filing_check and self.now() - self.last_filing_check < timedelta(minutes=10):
            return
        self.last_filing_check = self.now()
        for pos in self.store.positions():
            if pos["reason"]:
                continue
            try:
                bad = self.broken_promise(pos)
            except DartError as error:       # 공시를 못 봐도 손절은 계속해야 합니다
                self.log(f"{pos['name']} 공시 확인 오류: {error}")
                continue
            if bad:
                self.log(f"{pos['name']}: 약속과 어긋나는 공시가 나와 팝니다({bad})")
                self.store.run("UPDATE positions SET reason=? WHERE id=?", f"약속과 어긋나는 공시 {bad}", pos["id"])

    def recover(self):
        """켜질 때 남은 주문을 취소하고, 기록과 실제 잔고를 맞춥니다."""
        for o in self.kiwoom.unfilled():
            self.kiwoom.cancel(o["no"], o["code"])
            self.log(f"{o['code']}: 이전에 남은 주문을 취소했습니다")
        held = self.kiwoom.account()["held"]
        known = {p["code"] for p in self.store.positions()}
        for pos in self.store.positions():
            if pos["code"] not in held:
                self.store.run("UPDATE positions SET open=0, exit_day=?, reason=COALESCE(reason,'잔고에 없음') "
                               "WHERE id=?", self.today, pos["id"])
        for code, h in held.items():
            if code in known:
                continue
            plan = self.store.all("SELECT * FROM decisions WHERE code=? AND bought=1 ORDER BY day DESC LIMIT 1", code)
            if plan:                     # 주문 직후 꺼져서 기록이 빠진 경우
                self.record(plan[0], plan[0]["day"], h)
                self.log(f"{plan[0]['name']}: 빠진 보유 기록을 되살렸습니다")
            else:
                self.log(f"{h['name']}({code}): 에이전트가 사지 않은 종목이라 건드리지 않습니다")

    # ---- 하루 ----
    def step(self):
        """지금 시각에 할 일을 한 번 합니다. 다음에 깨어날 때까지의 초를 돌려줍니다."""
        now, hm = self.now(), self.now().strftime("%H:%M")
        if now.weekday() >= 5 or hm < "08:20" or hm >= "15:30":
            return 300
        if hm < "09:00":
            if self.store.get("prepared") != self.today:
                self.prepare()
            opening = self.now().replace(hour=9, minute=0, second=0, microsecond=0)
            return min(max((opening - self.now()).total_seconds(), 1), 15)
        days = self.trading_days()
        if not days or days[0] != self.today:
            return 5 if hm < "09:05" else 60     # 휴장일이거나 아직 첫 거래가 없습니다
        acct = self.check_prices(days)           # 무슨 일이 있어도 손절부터 봅니다
        self.check_total_loss(acct["asset"])
        # 시험이 시가 매수 기준이라, 늦게 켜졌으면 그날은 새로 사지 않습니다
        if hm < "09:30" and self.store.get("opened") != self.today:
            if self.store.get("prepared") != self.today:
                try:
                    self.prepare()
                except DartError as error:
                    self.log(f"공시 확인 오류, 잠시 뒤 다시 봅니다: {error}")
                    return 20
            self.open_buys()
        self.check_filings()
        return 20

    def run(self):
        ready = False
        while True:
            try:
                if not ready:
                    self.recover()
                    ready = True
                    self.log("잔고와 기록을 맞췄습니다. 끄려면 Ctrl+C를 누르세요")
                wait = self.step()
            except (KiwoomError, DartError) as error:
                self.log(f"연결 오류, 잔고부터 다시 확인합니다: {error}")
                ready, wait = False, 20
            except Exception as error:           # 예상 못 한 오류로 꺼지면 손절도 멈추므로 계속 돕니다
                self.log(f"알 수 없는 오류, 잔고부터 다시 확인합니다: {type(error).__name__} {error}")
                ready, wait = False, 20
            self.sleep(wait)
