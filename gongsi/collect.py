"""과거 공시를 모아 data 폴더에 저장합니다. 중간에 멈춰도 다시 실행하면 이어서 받습니다.

1. 2022년부터 전 상장사(코스피, 코스닥) 공시 목록
2. 자사주 약속 금액
3. 자사주 결과보고서 원문
"""
import csv
import json
import time
from datetime import date, timedelta
from pathlib import Path

from . import config as c
from .dart import DartError, find, won

START = date(2022, 1, 1)
KINDS = {"B": "주요사항보고", "E": "기타공시", "I": "거래소공시"}
FIELDS = ["rcept_dt", "rcept_no", "corp_code", "stock_code", "corp_cls", "corp_name", "report_nm"]
AMOUNTS = {"tsstkAqDecsn.json": ("aqpln_prc_ostk", "aqpln_prc_estk"), "tsstkAqTrctrCnsDecsn.json": ("ctr_prc",)}


class Limit(Exception):
    """하루 사용 한도를 다 썼을 때"""


def ask(fn, *args):
    """서버가 잠깐 답하지 않으면 조금 쉬었다가 다시 묻습니다."""
    for wait in (2, 10, 40, None):
        try:
            time.sleep(0.05)
            return fn(*args)
        except DartError as error:
            if "OpenDART 020" in str(error):
                raise Limit from None
            fatal = any(f"OpenDART {n}" in str(error) for n in ("010", "011", "012", "100", "101", "901"))
            if wait is None or fatal:
                raise
            time.sleep(wait)


def months(end):
    d = START
    while d <= end:
        nxt = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        yield d, min(nxt - timedelta(days=1), end)
        d = nxt


def save(path, text):
    """쓰다가 꺼져도 반쪽 파일이 남지 않게 합니다."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


class Progress:
    def __init__(self, name, total):
        self.name, self.total, self.done, self.new, self.t0 = name, total, 0, 0, time.time()
        self.last = 0

    def step(self, fetched=True):
        self.done += 1
        self.new += fetched
        if time.time() - self.last > 5 or self.done == self.total:
            self.last = time.time()
            left = (time.time() - self.t0) / self.new * (self.total - self.done) / 60 if self.new else 0
            print(f"\r{self.name} {self.done}/{self.total}, 약 {left:.0f}분 남음      ", end="", flush=True)
        if self.done == self.total:
            print()


def lists(dart, root, today):
    jobs = [(k, cls, a, b) for k in KINDS for cls in "YK" for a, b in months(today)]
    bar = Progress("1/3 공시 목록", len(jobs))
    for kind, cls, a, b in jobs:
        path = root / "list" / f"{kind}_{cls}_{a:%Y%m}.csv"
        # 이번 달은 공시가 계속 늘어나므로 다시 받습니다
        fresh = not path.exists() or b == today
        if fresh:
            rows, page = [], 1
            while True:
                data = ask(dart._json, "list.json", {
                    "bgn_de": f"{a:%Y%m%d}", "end_de": f"{b:%Y%m%d}", "pblntf_ty": kind, "corp_cls": cls,
                    "page_no": page, "page_count": 100})
                rows += data["list"]
                if page >= int(data["total_page"]):
                    break
                page += 1
            lines = [FIELDS] + [[str(r.get(f, "")).strip() for f in FIELDS] for r in rows]
            tmp = path.with_suffix(".tmp")
            with open(tmp, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerows(lines)
            tmp.replace(path)
        bar.step(fresh)


def read_lists(root, kinds):
    out = []
    for path in sorted((root / "list").glob("*.csv")):
        if path.name[0] in kinds:
            with open(path, encoding="utf-8") as f:
                out += list(csv.DictReader(f))
    return out


def amounts(dart, root, today):
    """회사마다 약속 금액을 받습니다. {접수번호: 금액}"""
    promises = find(read_lists(root, "B"), c.PROMISE)
    corps = sorted({(r["corp_code"], "tsstkAqTrctrCnsDecsn.json" if "신탁계약체결" in r["report_nm"] else "tsstkAqDecsn.json")
                    for r in promises})
    path = root / "amounts.json"
    got = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    bar = Progress("2/3 약속 금액", len(corps))
    try:
        for corp, api in corps:
            name = f"{corp}/{api}"
            need = name not in got
            if need:
                data = ask(dart._json, api, {"corp_code": corp, "bgn_de": f"{START:%Y%m%d}", "end_de": f"{today:%Y%m%d}"})
                got[name] = {r["rcept_no"]: sum(won(r.get(f)) or 0 for f in AMOUNTS[api]) for r in data["list"]}
            bar.step(need)
            if need and bar.new % 100 == 0:
                save(path, json.dumps(got))
    finally:
        save(path, json.dumps(got))


def documents(dart, root):
    rows = find(read_lists(root, KINDS), c.RESULT + ("취득상황보고서",))
    bar = Progress("3/3 결과보고서 원문", len(rows))
    failed = 0
    for r in rows:
        path = root / "docs" / f"{r['rcept_no']}.txt"
        need = not path.exists()
        if need:
            try:
                save(path, ask(dart.document, r["rcept_no"]))
            except DartError as error:
                if "원문을 열 수 없습니다" not in str(error):
                    raise
                failed += 1
        bar.step(need)
    if failed:
        print(f"원문을 열 수 없는 보고서 {failed}건은 넘어갔습니다")
    return len(rows)


def collect(dart, root="data", today=None):
    root, today = Path(root), today or date.today()
    for sub in ("list", "docs"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    print("과거 공시를 모읍니다. 멈추려면 Ctrl+C를 누르세요. 다시 실행하면 이어서 받습니다.")
    try:
        lists(dart, root, today)
        amounts(dart, root, today)
        n = documents(dart, root)
    except Limit:
        print("\nOpenDART 하루 사용 한도를 다 썼습니다. 내일 같은 명령을 다시 실행하면 이어서 받습니다.")
        return False
    print(f"다 모았습니다. 결과보고서 {n}건, 저장 위치 {root.resolve()}")
    return True
