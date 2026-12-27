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
    month, today, value = month_change(bars), day_change(bars), avg_value(bars)
    text = f"20거래일 {pct(month)}, 공시 당일 {pct(today)}"
    if cap < c.MIN_CAP:
        return Check("주가 흐름", BLOCK, f"시가총액 {cap:,.0f}억 원으로 너무 작습니다")
    if value < c.MIN_VALUE:
        return Check("주가 흐름", BLOCK, f"하루 거래대금 {value / 100:,.1f}억 원으로 너무 적습니다")
    if month >= 0:
        return Check("주가 흐름", BLOCK, f"{text}. 20거래일 동안 내린 종목만 삽니다")
    return Check("주가 흐름", PASS, text)


def month_change(bars):
    return bars[0]["close"] / bars[20]["close"] - 1


def day_change(bars):
    return bars[0]["close"] / bars[1]["close"] - 1


def avg_value(bars):
    """20일 평균 거래대금(백만 원)"""
    return sum(b["value"] for b in bars[:20]) / 20


def conflict_check(rows):
    if rows:
        r = rows[0]
        return Check("충돌 공시", BLOCK, f"{r['rcept_dt']} {r['report_nm'].strip()}", r["rcept_no"])
    return Check("충돌 공시", PASS, "최근 120거래일 안에 처분·증자·사채 공시가 없습니다")


def size_check(amount, cap, today):
    """매입 규모와 공시 당일 주가로 등급을 정합니다. (확인, 비중, 매입 규모)를 돌려줍니다."""
    if not amount or not cap:
        return Check("매입 규모", BLOCK, "약속 금액을 확인할 수 없습니다"), 0.0, 0.0
    ratio, day = amount / (cap * 1e8), "내림" if today < 0 else "오름"
    text = f"약속 {eok(amount)}, 시가총액의 {ratio:.2%}"
    for name, want, low, high, weight in c.TIERS:
        if day == want and ratio >= low and (high is None or ratio < high):
            return Check("매입 규모", PASS, f"{text}, {name}등급"), weight, ratio
    need = "1%" if day == "내림" else "2%"
    return Check("매입 규모", BLOCK, f"{text}. 당일 {day}일 때는 {need} 이상이어야 합니다"), 0.0, ratio


def promise_check(records):
    """끝난 약속만 모아 실제로 산 금액 ÷ 약속한 금액을 계산합니다.

    records: [{no, said, bought, quote}], 날짜순
    """
    if not records:
        return Check("약속 이행", PASS, "최근 3년 안에 끝난 약속이 없습니다")
    said, bought = sum(r["said"] for r in records), sum(r["bought"] for r in records)
    rate = bought / said
    text = f"최근 3년 약속 {eok(said)} 중 {eok(bought)}을 사서 {rate:.1%}를 지켰습니다"
    source = " / ".join(f"{r['no']}: {r['quote']}" for r in records)
    return Check("약속 이행", BLOCK if rate < c.BLOCK_RATE else PASS, text, source)


def new_money_check(amount, records):
    """직전 약속에서 쓰지 않은 돈을 다시 발표한 것인지 봅니다."""
    if not records or not amount:
        return Check("새 자금", PASS, "비교할 직전 약속이 없습니다")
    left = max(records[-1]["said"] - records[-1]["bought"], 0)
    text = f"이번 약속 {eok(amount)}, 직전 약속에서 남은 금액 {eok(left)}"
    return Check("새 자금", PASS if amount > left else BLOCK, text)


def decide(checks, weight):
    """차단이나 보류가 하나라도 있으면 사지 않고, 절반이 하나면 반만 삽니다."""
    kinds = [x.verdict for x in checks]
    if BLOCK in kinds or HOLD in kinds or kinds.count(HALF) >= 2:
        return 0.0
    return weight * (0.5 if HALF in kinds else 1)
