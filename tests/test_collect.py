from datetime import date

import pytest

from gongsi import collect as col
from gongsi.dart import DartError


class FakeDart:
    def __init__(self, limit=10**9):
        self.calls, self.limit = 0, limit

    def tick(self):
        self.calls += 1
        if self.calls > self.limit:
            raise DartError("OpenDART 020: 요청 제한을 초과하였습니다")

    def _json(self, path, p):
        self.tick()
        if path == "list.json":
            if p["pblntf_ty"] == "I":
                return {"list": [], "total_page": 0}
            name = "주요사항보고서(자기주식취득신탁계약체결결정)" if p["pblntf_ty"] == "B" else "신탁계약해지결과보고서"
            no = f"{p['bgn_de']}{p['pblntf_ty']}{p['corp_cls']}{p['page_no']}"
            return {"total_page": 2, "list": [{"rcept_dt": p["bgn_de"], "rcept_no": no, "corp_code": p["corp_cls"],
                                               "stock_code": "1", "corp_cls": p["corp_cls"], "corp_name": "가,나", "report_nm": name}]}
        return {"list": [{"rcept_no": "1", "ctr_prc": "5,000"}]}

    def document(self, no):
        self.tick()
        return "취득금액 1,000"


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(col.time, "sleep", lambda s: None)
    monkeypatch.setattr(col, "START", date(2026, 10, 1))


def test_collect_and_resume(tmp_path):
    today = date(2026, 12, 27)
    assert not col.collect(FakeDart(limit=15), tmp_path, today)      # 한도에 걸리면 멈춥니다
    d = FakeDart()
    assert col.collect(d, tmp_path, today)
    assert len(list((tmp_path / "docs").glob("*.txt"))) == 12
    assert '"1": 5000' in (tmp_path / "amounts.json").read_text()
    again = FakeDart()
    assert col.collect(again, tmp_path, today)
    assert again.calls == 10                                          # 이번 달 목록만 다시 받습니다
    assert not list(tmp_path.rglob("*.tmp"))
