"""과거 시험 결과를 다시 계산합니다.  python backtest/report.py

events_242.csv는 2023~2026년 자사주 공시 242건을 공시 다음 거래일 시가에 사서
5거래일째 종가에 팔았을 때의 수익률입니다(거래비용 0.43%, 손절 -10% 반영).
"""
import csv
from collections import defaultdict
from pathlib import Path

with open(Path(__file__).with_name("events_242.csv"), encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
RET = list(rows[0])[-1]


def line(name, picked):
    r = [float(x[RET]) for x in picked]
    if r:
        print(f"{name}: {len(r)}건, 승률 {sum(v > 0 for v in r) / len(r):.0%}, 평균 {sum(r) / len(r):+.2f}%, "
              f"최저 {min(r):+.1f}%")


final = [r for r in rows if r["최종 조건 해당"] == "예"]
line("자사주 공시 전체", rows)
line("주가가 내렸고 충돌 공시 없음", [r for r in rows if r["하락·충돌없음"] == "예"])
line("그중 공시 당일에도 내림(최종 조건)", final)
line("그중 시가총액 5조 원 미만", [r for r in final if r["비중"] == "25%"])
years = defaultdict(list)
for r in final:
    years[r["공시일"][:4]].append(r)
for y in sorted(years):
    line(f"  {y}년", years[y])
print("약속 이행 확인은 이 결과에 들어 있지 않습니다. 과거 결과가 미래 수익을 보장하지는 않습니다.")
