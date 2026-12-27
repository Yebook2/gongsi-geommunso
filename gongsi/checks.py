"""다섯 가지 확인. 계산과 판정은 모두 코드가 합니다."""
from dataclasses import dataclass

from . import config as c

PASS, HALF, BLOCK, HOLD, NOTE = "통과", "절반", "차단", "보류", "참고"


@dataclass
class Check:
    name: str
    verdict: str
    detail: str
    source: str = ""      # 근거가 된 공시 접수번호와 인용문


def pct(x):
    return f"{x:+.1%}"


def eok(x):
    return f"{x / 1e8:,.1f}억 원"


def price_check(bars, cap):
    """주가 흐름과 크기. bars[0]이 공시가 나온 날(또는 그 직전 거래일)입니다."""
    if len(bars) < 21:
        return Check("주가 흐름", BLOCK, "시세가 21일치보다 적습니다")
    if not (bars[0]["close"] and bars[1]["close"] and bars[20]["close"]):
        return Check("주가 흐름", HOLD, "시세에 빈 값이 있습니다")
    month = bars[0]["close"] / bars[20]["close"] - 1
    today = bars[0]["close"] / bars[1]["close"] - 1
    value = avg_value(bars)
    text = f"20거래일 {pct(month)}, 공시 당일 {pct(today)}"
    if cap < c.MIN_CAP:
        return Check("주가 흐름", BLOCK, f"시가총액 {cap:,.0f}억 원으로 너무 작습니다")
    if value < c.MIN_VALUE:
        return Check("주가 흐름", BLOCK, f"하루 거래대금 {value / 100:,.1f}억 원으로 너무 적습니다")
    if month >= 0 or today >= 0:
        return Check("주가 흐름", BLOCK, f"{text}. 둘 다 내린 종목만 삽니다")
    return Check("주가 흐름", PASS, text)


def avg_value(bars):
    """20일 평균 거래대금(백만 원)"""
    return sum(b["value"] for b in bars[:20]) / 20


def conflict_check(rows, insider_won):
    if rows:
        r = rows[0]
        return Check("충돌 공시", BLOCK, f"{r['rcept_dt']} {r['report_nm'].strip()}", r["rcept_no"])
    if insider_won >= c.INSIDER_WON:
        return Check("충돌 공시", HALF, f"최근 두 달 임원·주요주주 매도 약 {eok(insider_won)}")
    return Check("충돌 공시", PASS, "최근 120거래일 안에 처분·증자·사채 공시가 없습니다")


def promise_check(promises, amounts, matches):
    """끝난 약속만 모아 실제로 산 금액 ÷ 약속한 금액을 계산합니다.

    promises: 이전 약속 공시 목록, amounts: {접수번호: 약속 금액}
    matches: [{promise, bought, quote, result, final}]
    """
    if not promises:
        return Check("약속 이행", HALF, "최근 3년 안에 약속한 적이 없어 비교할 기록이 없습니다")
    done = {}
    for m in matches:
        if m["final"] and amounts.get(m["promise"]):
            old = done.get(m["promise"])
            if not old or m["bought"] > old["bought"]:
                done[m["promise"]] = m
    if not done:
        return Check("약속 이행", HALF, "끝난 약속이 없어 이행 여부를 아직 알 수 없습니다")
    said = sum(amounts[p] for p in done)
    bought = sum(m["bought"] for m in done.values())
    rate = bought / said
    text = f"약속 {eok(said)} 중 {eok(bought)}을 사서 {rate:.1%}를 지켰습니다"
    source = " / ".join(f"{m['result']}: {m['quote']}" for m in done.values())
    verdict = PASS if rate >= c.PASS_RATE else BLOCK if rate < c.BLOCK_RATE else HALF
    return Check("약속 이행", verdict, text, source)


def new_money_check(amount, last, amounts, matches):
    """직전 약속에서 쓰지 않은 돈을 다시 발표한 것인지 봅니다."""
    if amount is None:
        return Check("새 자금", NOTE, "금액이 없는 공시라 비교하지 않았습니다")
    if not last or not amounts.get(last):
        return Check("새 자금", PASS, f"새로 약속한 금액 {eok(amount)}")
    bought = [m["bought"] for m in matches if m["promise"] == last]
    if not bought:
        return Check("새 자금", NOTE, "직전 약속의 결과를 아직 알 수 없습니다")
    left = max(amounts[last] - max(bought), 0)
    fresh = amount - left
    text = f"이번 약속 {eok(amount)}, 직전 약속에서 남은 금액 {eok(left)}"
    return Check("새 자금", PASS if fresh > 0 else BLOCK, text)


def size_check(amount, cap):
    if not amount or not cap:
        return Check("매입 규모", NOTE, "금액이 없어 순서를 뒤로 미룹니다"), 0.0
    ratio = amount / (cap * 1e8)
    return Check("매입 규모", NOTE, f"시가총액의 {ratio:.2%}"), ratio


def base_weight(cap, value):
    main = c.SMALL_CAP <= cap < c.BIG_CAP and value >= c.SMALL_VALUE
    return c.WEIGHT_MAIN if main else c.WEIGHT_LOW


def decide(checks, cap, value):
    """확인 결과를 비중으로 바꿉니다. 차단이나 보류가 하나라도 있으면 0입니다."""
    kinds = [x.verdict for x in checks]
    if BLOCK in kinds or HOLD in kinds:
        return 0.0
    halves = kinds.count(HALF)
    if halves >= 2:
        return 0.0
    return base_weight(cap, value) * (0.5 if halves else 1)
