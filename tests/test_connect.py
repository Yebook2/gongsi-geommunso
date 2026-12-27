"""진짜 HTTP로 주고받는 부분을 가짜 서버로 확인합니다."""
import io
import json
import threading
import zipfile
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from gongsi import config as c
from gongsi.dart import Dart, DartError, find, to_text
from gongsi.kiwoom import Kiwoom, KiwoomError, safe_url


class H(BaseHTTPRequestHandler):
    seen, expire, busy = [], False, False

    def log_message(self, *a):
        pass

    def out(self, body, code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/document.xml":
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w") as z:
                z.writestr(q["rcept_no"] + ".xml", "<P>계약금액(원)</P><TD>5,000,000,000</TD>".encode("euc-kr"))
            return self.out(b.getvalue())
        if u.path == "/broken.json":
            return self.out({}, 500)
        if u.path == "/tsstkAqTrctrCnsDecsn.json":
            return self.out({"status": "000", "list": [{"rcept_no": "20270212000001", "ctr_prc": "5,000,000,000"}]})
        if u.path == "/list.json":
            page = int(q["page_no"])
            return self.out({"status": "000", "total_page": 2, "list": [{"report_nm": f"p{page}"}]})
        self.out({"status": "013"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/oauth2/token":
            if H.busy:
                H.busy = False
                return self.out({"return_code": 5, "return_msg": "허용된 요청 개수를 초과하였습니다[1700:...]"})
            return self.out({"token": "TOKEN", "return_code": 0})
        if H.expire:
            H.expire = False
            return self.out({"return_code": 3, "return_msg": "인증 실패[8005:Token이 유효하지 않습니다]"})
        i = self.headers["api-id"]
        H.seen.append((i, body))
        self.out({"kt00018": {"prsm_dpst_aset_amt": "000001000000", "acnt_evlt_remn_indv_tot": [
                     {"stk_cd": "A005930", "stk_nm": "시험", "rmnd_qty": "000003", "pur_pric": "000100",
                      "cur_prc": "-000090", "trde_able_qty": "3"}]},
                  "ka10004": {"sel_fpr_bid": "-70100"},
                  "kt10000": {"ord_no": "0000024", "return_code": 0}}.get(i, {"return_code": 5, "return_msg": "오류"}))


@pytest.fixture
def server(monkeypatch):
    for k in ("DART_KEY", "KIWOOM_MOCK_APPKEY", "KIWOOM_MOCK_SECRET"):
        monkeypatch.setenv(k, "SECRETVALUE")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    s = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    H.seen.clear()
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


def test_dart(server):
    d = Dart(server)
    assert len(d.list(date(2027, 1, 1), date(2027, 2, 1), "B")) == 2
    assert "5,000,000,000" in d.document("20270212000001")
    row = {"rcept_no": "20270212000001", "rcept_dt": "20270212", "corp_code": "1",
           "report_nm": "주요사항보고서(자기주식취득신탁계약체결결정)"}
    assert d.amount(row) == 5_000_000_000


def test_key_is_not_in_error(server):
    with pytest.raises(DartError) as e:
        Dart(server)._json("broken.json", {})
    assert "SECRETVALUE" not in str(e.value)
    assert "SECRETVALUE" not in c.redact("https://x/list.json?crtfc_key=SECRETVALUE&a=1")


def test_kiwoom(server, monkeypatch):
    k = Kiwoom(server, pause=0)
    H.expire = True                                      # 토큰이 만료돼도 다시 로그인합니다
    a = k.account()
    assert a["asset"] == 1_000_000 and a["held"]["005930"]["price"] == 90
    assert k.ask("005930") == 70100
    with pytest.raises(KiwoomError):
        k.order("buy", "005930", 1)                      # DRY_RUN 기본값은 켜짐
    assert not [x for x in H.seen if x[0] == "kt10000"]
    monkeypatch.setenv("DRY_RUN", "0")
    assert k.order("buy", "005930", 2, 70100) == "0000024"
    assert H.seen[-1][1] == {"dmst_stex_tp": "KRX", "stk_cd": "005930", "ord_qty": "2", "ord_uv": "70100",
                             "trde_tp": "0", "cond_uv": ""}


def test_order_is_not_sent_twice(server, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    k = Kiwoom(server, pause=0)
    with pytest.raises(KiwoomError):
        k.order("sell", "005930", 1)
    assert len([x for x in H.seen if x[0] == "kt10001"]) == 1


def test_only_mock_server():
    with pytest.raises(KiwoomError):
        safe_url("https://api.kiwoom.com")


def test_names():
    names = ["주요사항보고서(자기주식취득결정)", "[기재정정]주요사항보고서(자기주식취득결정)",
             "자기주식취득결정(자회사의 주요경영사항)", "주요사항보고서(자기주식취득신탁계약해지결정)"]
    assert len(find([{"report_nm": n} for n in names], c.BUYBACK)) == 1
    assert to_text("<TITLE>가</TITLE><P>나&nbsp;다</P>".encode()) == "가\n나 다"


def test_login_waits_when_busy(server):
    H.busy = True
    assert Kiwoom(server, pause=0).account()["asset"] == 1_000_000


def test_key_shape(monkeypatch, tmp_path, capsys):
    from gongsi import __main__ as m
    dart, app, secret = "a1" * 20, "Ab_-" * 10, "Cd_-" * 10
    typed = iter(["bash setup.sh", dart + "\n", dart, "\x1b[200~" + app + "\x1b[201~", ""])
    monkeypatch.setattr(m.getpass, "getpass", lambda *_: next(typed))
    (tmp_path / ".env").write_text("DART_KEY=wrong\nKIWOOM_MOCK_APPKEY=\nKIWOOM_MOCK_SECRET=short\nDRY_RUN=1\n")
    m.keys(False)
    assert (tmp_path / ".env").read_text() == f"DART_KEY={dart}\nKIWOOM_MOCK_APPKEY={app}\nKIWOOM_MOCK_SECRET=\nDRY_RUN=1\n"
    out = capsys.readouterr().out
    assert "wrong" not in out and dart not in out
    monkeypatch.setattr(m.getpass, "getpass", lambda *_: secret)
    m.keys(False)                                        # 이제 비어 있는 시크릿키만 묻습니다
    assert f"KIWOOM_MOCK_SECRET={secret}" in (tmp_path / ".env").read_text()
