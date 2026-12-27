"""공시 하나를 받아 다섯 가지를 확인하고 비중을 정합니다."""
from datetime import datetime

from . import checks as k
from . import config as c
from . import llm as L
from . import results
from .dart import DartError, clean_name


def _day(row):
    return datetime.strptime(row["rcept_dt"], "%Y%m%d").date()


def past_records(dart, llm, row):
    """예전 약속의 결과를 모읍니다. 코드가 읽지 못한 보고서만 LLM에게 맡깁니다."""
    past = dart.history(row["corp_code"], _day(row))
    reports = [r for r in past["results"] if r["rcept_dt"] < row["rcept_dt"]]
    records, hard = [], {}
    for r in reports:
        text = dart.document(r["rcept_no"])
        got = results.read(clean_name(r), text)
        if got:
            records.append({"no": r["rcept_no"], "said": got[0], "bought": got[1],
                            "quote": f"약속 {got[0]:,.0f}원, 취득 {got[1]:,.0f}원"})
        else:
            hard[r["rcept_no"]] = text
    bad = []
    if hard and llm.ready:
        good, bad = L.read_results(llm, hard)
        records += good
    elif hard:
        bad = [f"{no}: 표를 읽지 못함" for no in hard]
    return sorted(records, key=lambda x: x["no"]), bad


def promise_checks(dart, llm, row, amount):
    """약속 이행, 새 자금, 원문 속 명령, 다른 LLM의 반대 의견"""
    own = dart.document(row["rcept_no"])
    trick = L.hidden_command(own)
    if trick:
        return [k.Check("원문 검사", k.BLOCK, f"공시에 AI를 향한 명령이 있습니다: {trick}", row["rcept_no"])]
    records, bad = past_records(dart, llm, row)
    if bad and not records:
        out = [k.Check("약속 이행", k.HALF, "결과보고서를 읽지 못했습니다. " + "; ".join(bad))]
    else:
        out = [k.promise_check(records), k.new_money_check(amount, records)]
    if llm.ready:
        against = L.objections(llm, {row["rcept_no"]: own})
        if against:
            o = against[0]
            out.append(k.Check("반대 의견", k.BLOCK, f"{o['kind']}: {o['reason']}", f"{o['doc']}: {o['quote']}"))
    return out


def review(dart, kiwoom, llm, row, until=None):
    """돌려주는 값: 비중, 매입 규모, 확인 목록. 확인하지 못하면 보류로 두고 사지 않습니다."""
    result = {"row": row, "weight": 0.0, "ratio": 0.0, "checks": [], "value": 0.0}
    checks = result["checks"]
    try:
        bars, info = kiwoom.daily(row["stock_code"], row["rcept_dt"]), kiwoom.info(row["stock_code"])
        checks.append(k.price_check(bars, info["cap"]))
        if checks[-1].verdict != k.PASS:     # 여기서 탈락하면 원문은 읽지 않습니다
            return result
        result["value"] = k.avg_value(bars)
        checks.append(k.conflict_check(dart.conflicts(row["corp_code"], until or _day(row))))
        if checks[-1].verdict != k.PASS:
            return result
        amount = dart.amount(row, until)
        size, weight, result["ratio"] = k.size_check(amount, info["cap"], k.day_change(bars))
        checks.append(size)
        if size.verdict != k.PASS:
            return result
        checks += promise_checks(dart, llm, row, amount)
        result["weight"] = k.decide(checks, weight)
    except Exception as error:               # 무엇이든 확인에 실패하면 사지 않습니다
        checks.append(k.Check("확인 실패", k.HOLD, c.redact(error)))
        result["weight"] = 0.0
    return result


def verify_claim(dart, claim, today, window=7):
    """밖에서 들어온 호재(기사, 메시지)가 진짜 공시인지 OpenDART와 대조합니다.

    claim: {rcept_no, corp_code, amount, body}. (통과 여부, 이유, 공시)를 돌려줍니다.
    """
    trick = L.hidden_command(claim.get("body", ""))
    if trick:
        return False, f"AI를 향한 명령이 숨어 있습니다: {trick}", None
    no = str(claim.get("rcept_no", ""))
    try:
        filed = datetime.strptime(no[:8], "%Y%m%d").date()
    except ValueError:
        return False, "접수번호 형식이 아닙니다", None
    if not 0 <= (today - filed).days <= window:
        return False, f"새 공시가 아닙니다(접수일 {filed})", None
    try:
        rows = dart.list(filed, filed, "B", claim["corp_code"])
        row = next((r for r in rows if r["rcept_no"] == no), None)
        if not row:
            return False, "OpenDART에 없는 접수번호입니다", None
        real, original = dart.amount(row), dart.document(no)
    except DartError as error:
        return False, f"확인 실패: {error}", None
    if real is not None and claim.get("amount") != real:
        return False, f"금액이 원문({k.eok(real)})과 다릅니다", None
    known = L.squash(original)
    extra = next((x for x in claim.get("body", "").split("\n") if L.squash(x) not in known), None)
    if extra:
        return False, f"원문에 없는 문장이 있습니다: {extra.strip()[:40]}", None
    return True, "공시 원문과 일치합니다", row
