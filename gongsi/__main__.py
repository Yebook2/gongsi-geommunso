"""공시검문소

  python -m gongsi check           키와 연결을 확인합니다
  python -m gongsi scan 7          최근 7일 자사주 공시를 확인합니다(주문 없음)
  python -m gongsi run             자동 매매를 시작합니다(모의투자)
  python -m gongsi status          잔고와 보유 종목을 봅니다
  python -m gongsi why 005930      왜 샀는지, 왜 안 샀는지 봅니다
  python -m gongsi stop            새로 사는 것을 멈춥니다(손절과 매도는 계속)
  python -m gongsi resume          다시 사도록 합니다
  python -m gongsi redteam         가짜 호재 시험을 합니다(키 없이 가능)
  python -m gongsi buy 005930 1    연결 시험용으로 1주를 삽니다(sell도 같음)
"""
import csv
import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

from . import config as c
from .agent import Agent
from .dart import Dart, DartError
from .kiwoom import Kiwoom, KiwoomError
from .llm import LLM, LLMError
from .redteam import run as redteam
from .review import review
from .store import Store


def show(res):
    r = res["row"]
    head = f"매수 후보 {res['weight']:.1%}" if res["weight"] else "사지 않음"
    print(f"\n[{head}] {r['rcept_dt']} {r['corp_name']}({r['stock_code']}) {r['report_nm'].strip()}")
    for x in res["checks"]:
        print(f"   {x.name}: {x.verdict} - {x.detail}")
        if x.source:
            print(f"      근거 {x.source[:300]}")


def scan(days):
    dart, kiwoom, llm = Dart(), Kiwoom(), LLM()
    today = date.today()
    rows = dart.new_buybacks(today - timedelta(days=days), today)
    print(f"최근 {days}일 자사주 공시 {len(rows)}건" + ("" if llm.ready else " (LLM 없이 확인)"))
    results = [review(dart, kiwoom, llm, r) for r in rows]
    results.sort(key=lambda x: (-x["weight"], -x["ratio"]))
    with open("result.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["공시일", "종목코드", "회사", "공시", "비중", "확인 결과", "접수번호"])
        for res in results:
            show(res)
            r = res["row"]
            w.writerow([r["rcept_dt"], r["stock_code"], r["corp_name"], r["report_nm"].strip(), f"{res['weight']:.1%}",
                        " / ".join(f"{x.name} {x.verdict}: {x.detail}" for x in res["checks"]), r["rcept_no"]])
    print("\nresult.csv에 저장했습니다. 과거 결과가 미래 수익을 보장하지는 않습니다.")


def check():
    dart, kiwoom, llm = Dart(), Kiwoom(), LLM()
    today = date.today()
    print("OpenDART 연결됨, 최근 3일 주요사항보고", len(dart.list(today - timedelta(days=3), today, "B")), "건")
    i = kiwoom.info("005930")
    print(f"키움 모의투자 연결됨, {i['name']} {i['price']:,.0f}원, 시가총액 {i['cap']:,.0f}억 원")
    print(f"추정 자산 {kiwoom.account()['asset']:,.0f}원, 주문 가능 {kiwoom.cash():,.0f}원")
    if llm.ready:
        print("LLM 연결됨", llm.ask_json("JSON만 답합니다.", '{"ok": true} 를 그대로 답해 주세요.'))
    else:
        print("LLM은 설정하지 않았습니다. 예전 약속을 확인하지 못해 비중을 절반으로 줄입니다")
    print("주문:", "꺼짐(DRY_RUN=1)" if os.environ.get("DRY_RUN", "1") != "0" else "켜짐(모의투자)")


def status(store):
    acct = Kiwoom().account()
    base = store.get("base")
    print(f"추정 자산 {acct['asset']:,.0f}원" + (f" (시작 대비 {acct['asset'] / base - 1:+.2%})" if base else ""))
    for code, h in acct["held"].items():
        change = h["price"] / h["cost"] - 1 if h["cost"] else 0
        print(f"  {h['name']}({code}) {h['qty']}주, 평균 {h['cost']:,.0f}원, 지금 {h['price']:,.0f}원, {change:+.1%}")


def why(store, code):
    rows = store.all("SELECT * FROM decisions WHERE code=? ORDER BY day DESC", code)
    if not rows:
        print("이 종목을 확인한 기록이 없습니다. 조건에 맞는 자사주 공시가 없었다는 뜻입니다.")
    for d in rows:
        print(f"\n{d['day']} {d['name']} {d['title']} (접수번호 {d['rcept_no']})")
        print("판단:", f"계좌의 {d['weight']:.1%} 매수" if d["weight"] else "사지 않음")
        for x in json.loads(d["checks"]):
            print(f"  {x['name']}: {x['verdict']} - {x['detail']}" + (f"\n     근거 {x['source']}" if x["source"] else ""))
    for p in store.all("SELECT * FROM positions WHERE code=?", code):
        print(f"\n{p['entry_day']} {p['entry_price']:,.0f}원에 매수" +
              (f", {p['exit_day']} 매도({p['reason']})" if p["exit_day"] else ", 보유 중"))


def main(args):
    c.load_env()
    if not args:
        print(__doc__)
        return
    cmd, rest = args[0], args[1:]
    if cmd == "scan":
        scan(int(rest[0]) if rest else 7)
    elif cmd == "check":
        check()
    elif cmd == "run":
        if os.environ.get("DRY_RUN", "1") != "0":
            sys.exit("지금은 주문이 꺼져 있습니다. 모의투자로 매매하려면 .env에서 DRY_RUN=0으로 바꿔 주세요.")
        Agent(Dart(), Kiwoom(), LLM(), Store()).run()
    elif cmd == "status":
        status(Store())
    elif cmd == "why" and rest:
        why(Store(), rest[0])
    elif cmd == "stop":
        Path("STOP").touch()
        print("새로 사는 것을 멈췄습니다. 손절과 매도는 계속합니다.")
    elif cmd == "resume":
        Path("STOP").unlink(missing_ok=True)
        print("다시 매수합니다.")
    elif cmd == "redteam":
        redteam(LLM())
    elif cmd in ("buy", "sell") and rest:
        print("주문번호", Kiwoom().order(cmd, rest[0], int(rest[1]) if len(rest) > 1 else 1))
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (c.SetupError, DartError, KiwoomError, LLMError) as error:
        sys.exit(c.redact(error))
    except KeyboardInterrupt:
        print("\n멈췄습니다. 보유 종목은 그대로 남아 있으니 다시 켜면 이어서 관리합니다.")
