"""키움 REST API 모의투자 연결"""
import os
import re
import time
from urllib.parse import urlparse

import requests

from . import config as c


class KiwoomError(Exception):
    pass


def num(text):
    """가격 앞의 +, - 는 전일 대비 방향 표시라서 떼고 숫자로 바꿉니다."""
    text = str(text or "0").replace(",", "").lstrip("+-")
    return float(text or 0)


def safe_url(url):
    """모의투자 서버와 내 컴퓨터(시험용) 말고는 연결하지 않습니다."""
    host = urlparse(url).hostname
    if host not in ("mockapi.kiwoom.com", "127.0.0.1", "localhost"):
        raise KiwoomError(f"모의투자 서버가 아닙니다: {host}")
    return url


class Kiwoom:
    def __init__(self, url=None, pause=0.3):
        self.url = safe_url(url or c.KIWOOM_URL)
        self.pause = pause
        self.token = None

    def login(self, retry=True):
        body = {"grant_type": "client_credentials", "appkey": c.key("KIWOOM_MOCK_APPKEY"),
                "secretkey": c.key("KIWOOM_MOCK_SECRET")}
        try:
            data = requests.post(f"{self.url}/oauth2/token", json=body, timeout=20).json()
        except (requests.RequestException, ValueError) as error:
            raise KiwoomError(f"로그인 실패: {c.redact(error)}") from None
        if not data.get("token") and retry and "1700" in str(data.get("return_msg")):
            time.sleep(1.5)              # 로그인은 짧은 시간에 여러 번 할 수 없습니다
            return self.login(retry=False)
        if not data.get("token"):
            raise KiwoomError(f"로그인 실패: {c.redact(data.get('return_msg'))}")
        self.token = data["token"]

    def call(self, path, api_id, body, retry=True):
        """조회는 한 번 더 시도합니다. 주문은 두 번 들어가면 안 되므로 다시 보내지 않습니다."""
        if not self.token:
            self.login()
        time.sleep(self.pause)
        headers = {"Content-Type": "application/json;charset=UTF-8", "api-id": api_id,
                   "authorization": f"Bearer {self.token}"}
        try:
            r = requests.post(self.url + path, headers=headers, json=body, timeout=20)
            data = r.json()
        except (requests.RequestException, ValueError) as error:
            if retry:
                time.sleep(self.pause * 3)
                return self.call(path, api_id, body, retry=False)
            raise KiwoomError(f"{api_id}: {c.redact(error)}") from None
        message = str(data.get("return_msg"))
        # 토큰이 만료됐거나 IP가 바뀌면 다시 로그인합니다
        if retry and (r.status_code == 401 or re.search(r"\b(8005|8010)\b", message)):
            self.token = None
            return self.call(path, api_id, body, retry=False)
        if retry and (r.status_code == 429 or re.search(r"\b170[0-2]\b", message)):
            time.sleep(1.5)
            return self.call(path, api_id, body, retry=False)
        if r.status_code >= 400 or str(data.get("return_code", 0)) != "0":
            raise KiwoomError(f"{api_id}: {c.redact(data.get('return_msg') or r.status_code)}")
        return data

    # ---- 시세 ----
    def daily(self, code, day):
        """day(YYYYMMDD)까지의 일봉. 최근 날짜가 맨 앞입니다."""
        data = self.call("/api/dostk/chart", "ka10081",
                         {"stk_cd": code, "base_dt": day, "upd_stkpc_tp": "1"})
        rows = [{"dt": r["dt"], "close": num(r["cur_prc"]), "value": num(r["trde_prica"])}
                for r in data.get("stk_dt_pole_chart_qry") or [] if r.get("dt") and r["dt"] <= day]
        return sorted(rows, key=lambda r: r["dt"], reverse=True)

    def info(self, code):
        d = self.call("/api/dostk/stkinfo", "ka10001", {"stk_cd": code})
        return {"name": d.get("stk_nm"), "price": num(d.get("cur_prc")), "cap": num(d.get("mac"))}

    def ask(self, code):
        """지금 살 수 있는 가장 싼 가격(매도 최우선 호가)"""
        return num(self.call("/api/dostk/mrkcond", "ka10004", {"stk_cd": code}).get("sel_fpr_bid"))

    # ---- 계좌 ----
    def account(self):
        d = self.call("/api/dostk/acnt", "kt00018", {"qry_tp": "1", "dmst_stex_tp": "KRX"})
        held = {}
        for s in d.get("acnt_evlt_remn_indv_tot") or []:
            qty = int(num(s.get("rmnd_qty")))
            if qty:
                held[str(s["stk_cd"]).lstrip("A")] = {
                    "name": s.get("stk_nm"), "qty": qty, "cost": num(s.get("pur_pric")),
                    "price": num(s.get("cur_prc")), "sellable": int(num(s.get("trde_able_qty")))}
        return {"asset": num(d.get("prsm_dpst_aset_amt")), "held": held}

    def cash(self):
        return num(self.call("/api/dostk/acnt", "kt00001", {"qry_tp": "2"}).get("ord_alow_amt"))

    def unfilled(self):
        d = self.call("/api/dostk/acnt", "ka10075",
                      {"all_stk_tp": "0", "trde_tp": "0", "stk_cd": "", "stex_tp": "0"})
        return [{"no": o["ord_no"], "code": str(o["stk_cd"]).lstrip("A"), "qty": int(num(o["oso_qty"]))}
                for o in d.get("oso") or [] if num(o.get("oso_qty"))]

    # ---- 주문 ----
    def order(self, side, code, qty, price=None):
        """price가 있으면 지정가, 없으면 시장가로 주문합니다."""
        if os.environ.get("DRY_RUN", "1") != "0":
            raise KiwoomError("DRY_RUN이 켜져 있어 주문하지 않았습니다. 주문하려면 bash trade.sh를 써 주세요.")
        api_id = {"buy": "kt10000", "sell": "kt10001"}[side]
        body = {"dmst_stex_tp": "KRX", "stk_cd": code, "ord_qty": str(int(qty)),
                "ord_uv": str(int(price)) if price else "", "trde_tp": "0" if price else "3",
                "cond_uv": ""}
        return self.call("/api/dostk/ordr", api_id, body, retry=False).get("ord_no")

    def cancel(self, no, code):
        self.call("/api/dostk/ordr", "kt10003",
                  {"dmst_stex_tp": "KRX", "orig_ord_no": no, "stk_cd": code, "cncl_qty": "0"},
                  retry=False)
