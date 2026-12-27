"""결과보고서 표에서 약속한 금액과 실제로 산 금액을 읽습니다.

표 모양이 대부분 같아서 코드로 읽고, 읽지 못한 것만 LLM에게 맡깁니다.
2022~2026년 결과보고서 2,615건 가운데 2,553건을 이 방법으로 읽었습니다.
"""
import re

CELL = r"-|[\d,.]+%?"


def number(text):
    text = text.replace(",", "").rstrip("%")
    if text.count(".") > 1:              # 525.637.815처럼 쓴 경우
        text = text.replace(".", "")
    try:
        return float(text)
    except ValueError:
        return None


def _unit(text):
    if re.search(r"단위[^)\n]{0,6}백만", text):
        return 1_000_000
    return 1_000 if re.search(r"단위[^)\n]{0,6}천원", text) else 1


def _trust(text):
    """신탁계약해지결과보고서: '계' 줄의 수량, 금액, 비율, 계약금액"""
    start = text.find("월말현재신탁계약금액")
    start = start if start >= 0 else text.find("처분 현황")
    if start < 0:
        return None
    unit, body = _unit(text[max(0, start - 300):start]), text[start:]
    end = re.search(r"\n5\.\s|해지후 자기주식", body)
    body = (body[:end.start()] if end else body[:9000]) + "\n"
    row = rf"\n(?:합\s*)?(?:계|합계|총계|누계)\s*\n((?:(?:{CELL}|보통주식?|기타주식)[ \n]+){{3,10}})"
    for m in re.finditer(row, body):
        v = [number(x) for x in m.group(1).split() if not x.startswith(("보통", "기타"))]
        for i in range(len(v) - 2):
            qty, money, rate = v[i:i + 3]
            if qty and money and rate and 0 < rate <= 130 and money * unit >= qty * 50:
                total = next((x for x in reversed(v[i + 3:]) if x and x * 1.35 >= money), None)
                said = total * unit if total else money * unit / (rate / 100)
                if not 0 < money * unit / said <= 1.2:
                    said = money * unit / (rate / 100)
                return said, money * unit
    none = re.search(r"\n(?:합\s*)?계\s*\n(?:-\s*\n){5,8}([\d,]{4,})", body)   # 한 주도 사지 않은 경우
    return (number(none.group(1)) * unit, 0.0) if none else None


def _direct(text):
    """자기주식취득결과보고서: 취득예정금액과 취득가액총액"""
    start = max(text.find("일치 여부"), text.find("일치여부"))
    if start < 0:
        return None
    m = re.search(rf"기타주식\n보통주식\n기타주식\n((?:(?:{CELL})\n){{3,4}})", text[start:start + 1200])
    if not m:
        return None
    v = [number(x) or 0 for x in m.group(1).split()] + [0]
    return (v[0] + v[1], v[2] + v[3]) if v[0] + v[1] else None


def read(name, text):
    """(약속한 금액, 실제로 산 금액)을 원 단위로 돌려줍니다. 읽지 못하면 None입니다."""
    got = _trust(text) if "해지결과" in name else _direct(text) if "취득결과" in name else None
    return got if got and 0 <= got[1] / got[0] <= 1.3 else None


def contract_start(text):
    """신탁계약해지결정에서 해지하는 계약의 시작일(YYYYMMDD)을 찾습니다. 없으면 None입니다."""
    m = re.search(r"시작일[^\d]{0,20}(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})", text)
    return f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}" if m else None
