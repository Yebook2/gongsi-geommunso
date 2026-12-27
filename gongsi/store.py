"""판단 근거와 매매 기록을 SQLite에 남깁니다. 프로그램이 꺼졌다 켜져도 이어집니다."""
import json
import sqlite3
from dataclasses import asdict

SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions(
  rcept_no TEXT PRIMARY KEY, day TEXT, code TEXT, name TEXT, corp_code TEXT, title TEXT,
  weight REAL, ratio REAL, value REAL, checks TEXT, bought INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS positions(
  id INTEGER PRIMARY KEY, code TEXT, name TEXT, corp_code TEXT, rcept_no TEXT,
  entry_day TEXT, entry_price REAL, qty INTEGER, open INTEGER DEFAULT 1,
  exit_day TEXT, exit_price REAL, reason TEXT);
CREATE TABLE IF NOT EXISTS log(at TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


class Store:
    def __init__(self, path="gongsi.db"):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def run(self, sql, *args):
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    def all(self, sql, *args):
        return [dict(r) for r in self.db.execute(sql, args)]

    def get(self, k, default=None):
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return json.loads(r["v"]) if r else default

    def set(self, k, v):
        self.run("INSERT OR REPLACE INTO kv VALUES(?,?)", k, json.dumps(v, ensure_ascii=False))

    def decision(self, day, res):
        r = res["row"]
        self.run("INSERT OR REPLACE INTO decisions(rcept_no,day,code,name,corp_code,title,weight,ratio,value,checks) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?)", r["rcept_no"], day, r["stock_code"], r["corp_name"], r["corp_code"],
                 r["report_nm"].strip(), res["weight"], res["ratio"], res["value"],
                 json.dumps([asdict(x) for x in res["checks"]], ensure_ascii=False))

    def positions(self):
        return self.all("SELECT * FROM positions WHERE open=1")
