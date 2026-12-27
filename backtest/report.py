"""과거 시험 결과를 다시 계산합니다.  python backtest/report.py

events.csv는 2022년 1월~2026년 12월 전 상장사의 자사주 취득·신탁 공시입니다. 시가총액 500억 원,
하루 거래대금 2억 원 이상만 남기고, 공시 다음 거래일 시가에 사서 5거래일째 종가에 팔았습니다.
거래비용 0.90%(모의투자 수수료 0.35%를 두 번, 세금)와 손절 -10%를 반영했습니다.
나중에 정정된 공시는 바로 다음 정정 공시의 금액을 썼습니다.
"""
import csv
from pathlib import Path

with open(Path(__file__).with_name("events.csv"), encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
RET, SAME, GRADE = "수익률%(비용 0.9% 반영)", "같은 날 전 종목 평균%", "등급"


def line(name, picked):
    r = [float(x[RET]) for x in picked]
    if r:
        same = sum(float(x[SAME]) for x in picked) / len(r)
        print(f"{name}: {len(r)}건, 승률 {sum(v > 0 for v in r) / len(r):.0%}, 평균 {sum(r) / len(r):+.2f}%, "
              f"같은 날 전 종목 {same:+.2f}%")


picked = [r for r in rows if r[GRADE] != "-"]
line("취득·신탁 공시 전체", rows)
for g, text in (("A", "규모 2% 이상, 당일 내림"), ("B", "규모 2% 이상, 당일 오름"), ("C", "규모 1~2%, 당일 내림")):
    line(f"{g} {text}", [r for r in picked if r[GRADE] == g])
line("합계", picked)
line("  2022~2024년", [r for r in picked if r["공시일"] < "2025"])
line("  2025~2026년", [r for r in picked if r["공시일"] >= "2025"])
print("기준은 전체 기간을 보고 정했습니다. 과거 결과가 미래 수익을 보장하지는 않습니다.")
