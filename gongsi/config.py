"""매매 규칙과 한도. LLM은 이 값을 바꿀 수 없습니다."""
import os
import re
from pathlib import Path

# ---- 종목 조건 ----
MIN_CAP = 500            # 시가총액 하한(억 원)
MIN_VALUE = 200          # 20일 평균 거래대금 하한(백만 원) = 2억 원
SMALL_CAP = 1000         # 이보다 작으면 체결이 어려워 비중을 줄입니다(억 원)
SMALL_VALUE = 500        # 5억 원(백만 원)
BIG_CAP = 50000          # 5조 원 이상은 공시 효과가 작아 비중을 줄입니다(억 원)
CONFLICT_DAYS = 175      # 달력 기준 약 120거래일
PROMISE_YEARS = 3
INSIDER_WON = 100_000_000  # 최근 두 달 임원·주요주주 매도가 1억 원을 넘으면 비중을 절반으로

# ---- 비중 ----
WEIGHT_MAIN = 0.25       # 시가총액 1천억~5조 원
WEIGHT_LOW = 0.10        # 그 밖의 회사
MAX_POSITIONS = 7
MAX_SHARE_OF_VALUE = 0.01  # 주문 금액은 하루 평균 거래대금의 1% 이하

# ---- 매도와 손실 한도 ----
STOP_LOSS = -0.10
HOLD_DAYS = 5            # 매수일을 포함한 거래일 수
SELL_TIME = "15:10"
DAY_LOSS_LIMIT = -0.03   # 하루 손실이 이만큼이면 그날 매수 중단
TOTAL_LOSS_LIMIT = -0.06  # 누적 손실이 이만큼이면 보유 수량을 절반으로
ORDER_WAIT = 300         # 미체결 주문을 기다리는 시간(초)

# ---- 약속 이행 기준 ----
PASS_RATE = 0.90
BLOCK_RATE = 0.70

# ---- 공시 이름 ----
BUYBACK = ("자기주식취득결정", "자기주식취득신탁계약체결결정", "주식소각결정")
PROMISE = ("자기주식취득결정", "자기주식취득신탁계약체결결정")
RESULT = ("자기주식취득결과보고서", "해지결과보고서", "취득상황보고서")
TERMINATE = ("자기주식취득신탁계약해지결정",)
CONFLICT = ("자기주식처분결정", "유상증자결정", "유무상증자결정", "전환사채권발행결정",
            "신주인수권부사채권발행결정", "교환사채권발행결정")

DART_URL = "https://opendart.fss.or.kr/api"
# 실전 서버 주소는 일부러 넣지 않았습니다. 이 대회는 모의투자만 허용합니다.
KIWOOM_URL = "https://mockapi.kiwoom.com"

SECRET_NAMES = ("DART_KEY", "KIWOOM_MOCK_APPKEY", "KIWOOM_MOCK_SECRET", "LLM_API_KEY")


class SetupError(Exception):
    """키나 설정이 빠졌을 때"""


def load_env(path=".env"):
    p = Path(path)
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def key(name):
    value = os.environ.get(name, "")
    if not value:
        raise SetupError(f"{name} 값이 없습니다. .env 파일을 확인해 주세요.")
    return value


def redact(text):
    """오류 문구와 기록에 키가 섞여 나가지 않도록 지웁니다."""
    text = str(text)
    for name in SECRET_NAMES:
        value = os.environ.get(name, "")
        if len(value) >= 4:
            text = text.replace(value, "***")
    text = re.sub(r"(crtfc_key=)[^&\s'\")]+", r"\1***", text)
    return re.sub(r"(Bearer\s+)\S+", r"\1***", text)
