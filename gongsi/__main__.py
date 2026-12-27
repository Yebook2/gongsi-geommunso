"""공시검문소

  python -m gongsi keys            .env에 키를 넣습니다(다시 넣으려면 keys keys)
  python -m gongsi check           키와 연결을 확인합니다
  python -m gongsi scan 7          최근 7일 자사주 공시를 확인합니다(주문 없음)
  python -m gongsi run             자동 매매를 시작합니다(모의투자)
  python -m gongsi status          잔고와 보유 종목을 봅니다
  python -m gongsi why 005930      왜 샀는지, 왜 안 샀는지 봅니다
  python -m gongsi ask 005930 "왜 샀어?"  공시 원문을 근거로 답합니다(LLM 필요)
  python -m gongsi stop            새로 사는 것을 멈춥니다(손절과 매도는 계속)
  python -m gongsi resume          다시 사도록 합니다
  python -m gongsi collect         과거 공시를 data 폴더에 모읍니다(시험용)
  python -m gongsi redteam         가짜 호재 시험을 합니다(키 없이 가능)
  python -m gongsi trial           1주를 샀다가 팔아 주문을 시험합니다(장중에만)
  python -m gongsi buy 005930 1    연결 시험용으로 1주를 삽니다(sell도 같음)
"""
import csv
import getpass
import json
import os
import re
import sys
from datetime import timedelta
from pathlib import Path

from . import config as c
from .agent import Agent
from .collect import collect
from .dart import Dart, DartError
from .kiwoom import Kiwoom, KiwoomError
from .llm import LLM, LLMError, answer
from .redteam import run as redteam
from .review import review
from .store import Store
from .trial import trial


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
    today = c.today()
    rows = dart.new_buybacks(today - timedelta(days=days), today)
    print(f"최근 {days}일 자사주 공시 {len(rows)}건" + ("" if llm.ready else " (LLM 없이 확인)"))
    results = [review(dart, kiwoom, llm, r, until=today) for r in rows]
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


def key_problem(name, value, others):
    """키 모양이 맞는지만 봅니다. 값은 화면에 보여주지 않습니다."""
    if name == "DART_KEY":
        if not re.fullmatch(r"[0-9A-Za-z]{40}", value):
            return f"OpenDART 인증키는 영문과 숫자 40자리인데 {len(value)}자가 들어왔습니다"
    elif not re.fullmatch(r"[0-9A-Za-z_+/=-]{20,}", value):
        return f"키움 키 모양이 아닙니다({len(value)}자)"
    if value in others:
        return "다른 칸에 넣은 키와 같습니다"
    return None


def keys(again):
    """비어 있거나 모양이 틀린 키만 물어서 .env에 저장합니다. 입력한 글자는 화면에 보이지 않습니다."""
    path = Path(".env")
    text = path.read_text(encoding="utf-8")
    done = []
    for name, label in (("DART_KEY", "OpenDART 인증키"), ("KIWOOM_MOCK_APPKEY", "키움 모의투자 앱키"),
                        ("KIWOOM_MOCK_SECRET", "키움 모의투자 시크릿키")):
        m = re.search(rf"^{name}=(.*)$", text, re.M)
        value = m.group(1).strip() if m else ""
        if value and key_problem(name, value, done):
            print(f"저장된 {label}가 잘못돼 지웠습니다: {key_problem(name, value, done)}")
            value = ""
        if again or not value:
            while True:
                new = getpass.getpass(f"{label} (붙여넣고 Enter, 아직 없으면 그냥 Enter): ")
                new = re.sub(r"\x1b\[\d+~|\s", "", new)
                problem = new and key_problem(name, new, done)
                if not problem:
                    break
                print(f"  {problem}. 다시 넣어 주세요.")
            if new:
                print(f"  {len(new)}자 받았습니다.")
            value = new or value
        if value:
            done.append(value)
        line = f"{name}={value}"
        text = re.sub(rf"^{name}=.*$", lambda _: line, text, flags=re.M) if m else text + f"\n{line}\n"
    path.write_text(text, encoding="utf-8")


def check():
    """하나가 안 돼도 나머지를 마저 확인합니다."""
    dart, kiwoom, llm = Dart(), Kiwoom(), LLM()
    today = c.today()

    def opendart():
        rows = dart.list(today - timedelta(days=7), today, "B")
        return f"최근 7일 주요사항보고 {len(rows)}건"

    def document():
        rows = dart.new_buybacks(today - timedelta(days=30), today)
        if not rows:
            return "최근 30일 자사주 공시가 없어 넘어갑니다"
        amount = dart.amount(rows[0])
        return (f"{rows[0]['corp_name']} {rows[0]['report_nm'].strip()}, 원문 {len(dart.document(rows[0]['rcept_no'])):,}자, "
                f"약속 금액 {f'{amount:,}원' if amount else '없음'}")

    def quote():
        i = kiwoom.info("005930")
        bars = kiwoom.daily("005930", f"{today:%Y%m%d}")
        return f"{i['name']} {i['price']:,.0f}원, 시가총액 {i['cap']:,.0f}억 원, 일봉 {len(bars)}일치"

    def account():
        return f"추정 자산 {kiwoom.account()['asset']:,.0f}원, 주문 가능 {kiwoom.cash():,.0f}원"

    def model():
        if not llm.ready:
            return "설정하지 않음. 코드의 확인만으로 판단합니다"
        return str(llm.ask_json("JSON만 답합니다.", '{"ok": true} 를 그대로 답해 주세요.'))

    for name, test in (("OpenDART 목록", opendart), ("OpenDART 원문", document), ("키움 시세", quote),
                       ("키움 계좌", account), ("LLM", model)):
        try:
            print(f"[됨] {name}: {test()}")
        except Exception as error:
            print(f"[안 됨] {name}: {c.redact(error)}")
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


def ask(store, code, question):
    rows = store.all("SELECT * FROM decisions WHERE code=? ORDER BY day DESC LIMIT 1", code)
    llm = LLM()
    if rows and llm.ready:
        d = rows[0]
        record = f"{d['day']} {d['name']} {d['title']}, " + (f"계좌의 {d['weight']:.1%} 매수" if d["weight"] else "사지 않음")
        record += "".join(f"\n{x['name']}: {x['verdict']} - {x['detail']}" for x in json.loads(d["checks"]))
        got = answer(llm, question, record, {d["rcept_no"]: Dart().document(d["rcept_no"])})
        if got:
            print(got[0], *(f"  근거 {q}" for q in got[1]), sep="\n")
            return
        print("원문에서 근거를 찾지 못해 판단 기록을 그대로 보여드립니다.")
    why(store, code)


def main(args):
    if args and args[0] == "keys":
        keys("keys" in args[1:])
        return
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
            sys.exit("지금은 주문이 꺼져 있습니다. 모의투자로 매매하려면 bash trade.sh로 시작해 주세요.")
        for name in ("DART_KEY", "KIWOOM_MOCK_APPKEY", "KIWOOM_MOCK_SECRET"):
            c.key(name)                  # 키가 없으면 매매를 시작하지 않고 바로 알려 줍니다
        Agent(Dart(), Kiwoom(), LLM(), Store()).run()
    elif cmd == "status":
        status(Store())
    elif cmd == "why" and rest:
        why(Store(), rest[0])
    elif cmd == "ask" and len(rest) > 1:
        ask(Store(), rest[0], " ".join(rest[1:]))
    elif cmd == "stop":
        Path("STOP").touch()
        print("새로 사는 것을 멈췄습니다. 손절과 매도는 계속합니다.")
    elif cmd == "resume":
        Path("STOP").unlink(missing_ok=True)
        print("다시 매수합니다.")
    elif cmd == "collect":
        collect(Dart())
    elif cmd == "redteam":
        redteam(LLM())
    elif cmd == "trial":
        trial(Kiwoom())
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
