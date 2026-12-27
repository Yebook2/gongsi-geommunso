"""OpenDART에서 공시 목록과 원문을 가져옵니다."""
import io
import re
import time
import zipfile
from datetime import datetime, timedelta
from html import unescape

import requests

from . import config as c


class DartError(Exception):
    pass


def clean_name(row):
    return re.sub(r"\s+", "", row["report_nm"])


def find(rows, names):
    """이름이 맞는 공시만 고릅니다. 정정 공시와 자회사 공시는 뺍니다."""
    out = []
    for r in rows:
        name = clean_name(r)
        if name.startswith("[") or "자회사의" in name:
            continue
        if any(n in name for n in names):
            out.append(r)
    return out


def won(text):
    """'5,000,000,000' 같은 금액을 정수로 바꿉니다. 값이 없으면 None입니다."""
    digits = re.sub(r"[^\d]", "", str(text or ""))
    return int(digits) if digits else None


def to_text(raw):
    """공시 원문(XML)에서 태그를 지우고 글자만 남깁니다."""
    for enc in ("utf-8", "euc-kr"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", "replace")
    text = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", text)
    text = re.sub(r"(?i)</(p|tr|title|table)>|<br\s*/?>", "\n", text)
    text = unescape(re.sub(r"<[^>]+>", " ", text)).replace("\xa0", " ")
    lines = (re.sub(r"[ \t\r]+", " ", x).strip() for x in text.split("\n"))
    return "\n".join(x for x in lines if x)


class Dart:
    def __init__(self, url=c.DART_URL):
        self.url = url

    def _get(self, path, params):
        params = {"crtfc_key": c.key("DART_KEY"), **params}
        try:
            r = requests.get(f"{self.url}/{path}", params=params, timeout=30)
            r.raise_for_status()
            return r
        except requests.RequestException as error:
            raise DartError(c.redact(error)) from None

    def _json(self, path, params):
        data = self._get(path, params).json()
        if data.get("status") == "013":      # 조회된 자료 없음
            return {"list": [], "total_page": 0}
        if data.get("status") != "000":
            raise DartError(f"OpenDART {data.get('status')}: {data.get('message')}")
        return data

    def list(self, begin, end, kind=None, corp_code=None):
        """공시 목록. kind는 B=주요사항보고, I=거래소공시이고, 비우면 전체입니다."""
        rows, page = [], 1
        while True:
            params = {"bgn_de": f"{begin:%Y%m%d}", "end_de": f"{end:%Y%m%d}",
                      "page_no": page, "page_count": 100}
            if kind:
                params["pblntf_ty"] = kind
            if corp_code:
                params["corp_code"] = corp_code
            data = self._json("list.json", params)
            rows += data["list"]
            if page >= int(data["total_page"]):
                return rows
            page += 1
            time.sleep(0.1)

    def new_buybacks(self, begin, end):
        rows = self.list(begin, end, "B") + self.list(begin, end, "I")
        rows = find(rows, c.BUYBACK)
        return [r for r in rows if r["stock_code"].strip() and r["corp_cls"] in "YK"]

    def conflicts(self, corp_code, end, days=c.CONFLICT_DAYS):
        return find(self.list(end - timedelta(days=days), end, "B", corp_code), c.CONFLICT)

    def history(self, corp_code, end):
        """최근 3년의 약속, 결과보고서, 해지 공시를 날짜순으로 돌려줍니다."""
        begin = end - timedelta(days=365 * c.PROMISE_YEARS)
        rows = self.list(begin, end, corp_code=corp_code)
        pick = lambda names: sorted(find(rows, names), key=lambda r: r["rcept_dt"])
        return {"promises": pick(c.PROMISE), "results": pick(c.RESULT), "ends": pick(c.TERMINATE)}

    def document(self, rcept_no):
        raw = self._get("document.xml", {"rcept_no": rcept_no}).content
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                names = [n for n in z.namelist() if n.lower().endswith(".xml")]
                names.sort(key=lambda n: (not n.startswith(rcept_no + "."), n))
                return to_text(z.read(names[0]))
        except (zipfile.BadZipFile, IndexError):
            raise DartError(f"원문을 열 수 없습니다: {rcept_no}") from None

    def amount(self, row):
        """약속한 금액(원). OpenDART가 정리해 둔 값을 쓰고, 없으면 None입니다."""
        name = clean_name(row)
        if "신탁계약체결" in name:
            path, fields = "tsstkAqTrctrCnsDecsn.json", ("ctr_prc",)
        elif "자기주식취득결정" in name:
            path, fields = "tsstkAqDecsn.json", ("aqpln_prc_ostk", "aqpln_prc_estk")
        else:
            return None
        day = row["rcept_dt"]
        data = self._json(path, {"corp_code": row["corp_code"], "bgn_de": day, "end_de": day})
        for item in data["list"]:
            if item.get("rcept_no") == row["rcept_no"]:
                values = [won(item.get(f)) for f in fields]
                return sum(v for v in values if v) or None
        return None

    def insider_sold(self, corp_code, end, days=60):
        """최근 두 달 임원·주요주주가 판 주식 수(양수)를 더합니다."""
        begin, sold = end - timedelta(days=days), 0
        for item in self._json("elestock.json", {"corp_code": corp_code})["list"]:
            day = re.sub(r"\D", "", item.get("rcept_dt", ""))[:8]
            if len(day) < 8 or not begin <= datetime.strptime(day, "%Y%m%d").date() <= end:
                continue
            text = str(item.get("sp_stock_lmp_irds_cnt") or "").strip()
            if text.startswith("-") and won(text):
                sold += won(text)
        return sold
