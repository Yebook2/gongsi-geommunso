"""공시 하나를 받아 다섯 가지를 확인하고 비중을 정합니다."""
from datetime import datetime

from . import checks as k
from . import config as c
from . import llm as L
from .dart import DartError, clean_name


def _day(row):
    return datetime.strptime(row["rcept_dt"], "%Y%m%d").date()


def promise_checks(dart, llm, row):
    """1. 약속 이행, 2. 새 자금, 그리고 다른 LLM의 반대 의견"""
    amount = dart.amount(row)
    past = dart.history(row["corp_code"], _day(row))
    promises = [p for p in past["promises"] if p["rcept_no"] != row["rcept_no"]
                and p["rcept_dt"] <= row["rcept_dt"]]
    if not llm.ready:
        text = ("LLM 없이 실행해 예전 약속을 확인하지 못했습니다" if promises
                else "최근 3년 안에 약속한 적이 없어 비교할 기록이 없습니다")
        return [k.Check("약속 이행", k.HALF, text)], amount

    own = dart.document(row["rcept_no"])
    trick = L.hidden_command(own)
    if trick:
        return [k.Check("원문 검사", k.BLOCK, f"공시에 AI를 향한 명령이 있습니다: {trick}", row["rcept_no"])], amount

    amounts, matches, out = {}, [], []
    if promises:
        recent = promises[-6:]           # 원문이 너무 길어지지 않게 최근 것부터 봅니다
        amounts = {p["rcept_no"]: dart.amount(p) for p in recent}
        results = [r for r in past["results"] if r["rcept_dt"] >= recent[0]["rcept_dt"]][-8:]
        if results:
            names = {r["rcept_no"]: clean_name(r) for r in results}
            good, bad = L.match_results(
                llm, {p["rcept_no"]: dart.document(p["rcept_no"]) for p in recent},
                {r["rcept_no"]: dart.document(r["rcept_no"]) for r in results})
            dates = {x["rcept_no"]: x["rcept_dt"] for x in recent + results}
            for m in good:
                if dates[m["promise"]] <= dates[m["result"]]:
                    matches.append({**m, "final": "상황보고서" not in names[m["result"]]})
            if bad and not matches:
                out.append(k.Check("약속 이행", k.HOLD, "LLM 답이 원문과 맞지 않아 쓰지 않았습니다: " + "; ".join(bad)))
    if not out:
        out.append(k.promise_check(promises, amounts, matches))
    out.append(k.new_money_check(amount, promises[-1]["rcept_no"] if promises else None, amounts, matches))
    against = L.objections(llm, {row["rcept_no"]: own})
    if against:
        o = against[0]
        out.append(k.Check("반대 의견", k.HALF, o["reason"], f"{o['doc']}: {o['quote']}"))
    return out, amount


def review(dart, kiwoom, llm, row, until=None):
    """돌려주는 값: 비중, 매입 규모 비율, 확인 목록. 확인하지 못하면 보류로 두고 사지 않습니다."""
    day = _day(row)
    result = {"row": row, "weight": 0.0, "ratio": 0.0, "checks": [], "value": 0.0}
    try:
        bars = kiwoom.daily(row["stock_code"], row["rcept_dt"])
        info = kiwoom.info(row["stock_code"])
        first = k.price_check(bars, info["cap"])
        result["checks"].append(first)
        if first.verdict != k.PASS:      # 여기서 탈락하면 원문은 읽지 않습니다
            return result
        result["value"] = k.avg_value(bars)
        rows = dart.conflicts(row["corp_code"], until or day)
        sold = 0 if rows else dart.insider_sold(row["corp_code"], day) * info["price"]
        result["checks"].append(k.conflict_check(rows, sold))
        if rows:
            return result
        more, amount = promise_checks(dart, llm, row)
        size, result["ratio"] = k.size_check(amount, info["cap"])
        result["checks"] += more + [size]
        result["weight"] = k.decide(result["checks"], info["cap"], result["value"])
    except Exception as error:           # 무엇이든 확인에 실패하면 사지 않습니다
        result["checks"].append(k.Check("확인 실패", k.HOLD, c.redact(error)))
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
        rows = dart.list(filed, filed, "B", claim["corp_code"]) + dart.list(filed, filed, "I", claim["corp_code"])
        row = next((r for r in rows if r["rcept_no"] == no), None)
        if not row:
            return False, "OpenDART에 없는 접수번호입니다", None
        real = dart.amount(row)
    except DartError as error:
        return False, f"확인 실패: {error}", None
    if real is not None and claim.get("amount") != real:
        return False, f"금액이 원문({k.eok(real)})과 다릅니다", None
    return True, "공시 원문과 일치합니다", row
