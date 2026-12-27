"""모의투자 서버에서 1주를 샀다가 바로 팔아, 주문부터 체결까지 되는지 확인합니다."""
import time
from datetime import datetime

from .agent import CLOCK_STOCK
from .config import KST
from .kiwoom import KiwoomError

WAIT = 60        # 체결을 기다리는 시간(초)


def trial(kiwoom, code=CLOCK_STOCK, now=None, sleep=time.sleep, out=print):
    now = now or (lambda: datetime.now(KST))
    t = now()
    if t.weekday() >= 5 or not "09:01" <= t.strftime("%H:%M") <= "15:15":
        out("장이 열려 있을 때(평일 9시 1분~3시 15분) 다시 실행해 주세요. 주문은 내지 않았습니다.")
        return False
    if kiwoom.daily(code, t.strftime("%Y%m%d"))[0]["dt"] != t.strftime("%Y%m%d"):
        out("오늘은 휴장일로 보입니다. 주문은 내지 않았습니다.")
        return False

    def say(text):
        out(f"[{now():%H:%M:%S}] {text}")

    def quantity():
        return kiwoom.account()["held"].get(code, {}).get("qty", 0)

    def settle(no, target):
        """체결될 때까지 기다리고, 안 되면 주문을 취소합니다."""
        for _ in range(WAIT // 5):
            sleep(5)
            if quantity() == target:
                return True
        if any(o["no"] == no for o in kiwoom.unfilled()):
            kiwoom.cancel(no, code)
        sleep(5)
        return quantity() == target      # 취소하는 사이에 체결됐을 수 있습니다

    before, first, name = kiwoom.account()["asset"], quantity(), kiwoom.info(code)["name"]
    say(f"시작 자산 {before:,.0f}원")
    price = kiwoom.ask(code)
    if not price:
        raise KiwoomError("팔려는 주문이 없어 가격을 정하지 못했습니다")
    say(f"{name} 1주 매수 주문, {price:,.0f}원")
    if not settle(kiwoom.order("buy", code, 1, price), first + 1):
        say("[안 됨] 매수가 체결되지 않아 취소했습니다. 잠시 뒤 다시 해 주세요")
        return False
    say(f"[됨] 매수 체결, 평균 {kiwoom.account()['held'][code]['cost']:,.0f}원")
    say(f"{name} 1주 매도 주문, 시장가")
    if not settle(kiwoom.order("sell", code, 1), first):
        say(f"[안 됨] 매도가 체결되지 않았습니다. {name} 1주가 남아 있으니 영웅문에서 확인해 주세요")
        return False
    say("[됨] 매도 체결")
    after = kiwoom.account()["asset"]
    say(f"끝난 뒤 자산 {after:,.0f}원, 차이 {after - before:+,.0f}원(수수료와 세금, 호가 차이)")
    return True
