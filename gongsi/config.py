"""매매 규칙과 한도. LLM은 이 값을 바꿀 수 없습니다."""
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")

# ---- 종목 조건 ----
MIN_CAP = 500            # 시가총액 하한(억 원)
MIN_VALUE = 200          # 20일 평균 거래대금 하한(백만 원) = 2억 원
CONFLICT_DAYS = 175      # 달력 기준 약 120거래일
PROMISE_YEARS = 3

# ---- 비중 ----
# (등급, 공시 당일 주가, 매입 규모 하한, 상한, 비중). 매입 규모는 약속 금액 ÷ 시가총액입니다.
# 2022~2024년과 2025~2026년을 나눠 두 기간 모두 비슷한 기준을 골랐습니다. backtest 폴더를 봐 주세요.
TIERS = (("A", "내림", 0.02, None, 0.25),
         ("B", "오름", 0.02, None, 0.15),
         ("C", "내림", 0.01, 0.02, 0.10))
MAX_POSITIONS = 7
MAX_SHARE_OF_VALUE = 0.01  # 주문 금액은 하루 평균 거래대금의 1% 이하

# ---- 매도와 손실 한도 ----
STOP_LOSS = -0.10
HOLD_DAYS = 5            # 매수일을 포함한 거래일 수
SELL_TIME = "15:10"
DAY_LOSS_LIMIT = -0.03   # 하루 손실이 이만큼이면 그날 매수 중단
TOTAL_LOSS_LIMIT = -0.06  # 누적 손실이 이만큼이면 보유 수량을 절반으로
ORDER_WAIT = 300         # 미체결 주문을 기다리는 시간(초)
LLM_TIMEOUT = 30         # 이보다 늦으면 그 종목은 사지 않습니다(초)

# ---- 약속 이행 기준 ----
BLOCK_RATE = 0.70        # 최근 3년 약속의 70%도 사지 않았으면 차단

# ---- 공시 이름 ----
# 주식소각결정은 뺐습니다. 새로 사는 것이 아니고, 시험에서 786건 승률 32%로 오히려 나빴습니다.
BUYBACK = PROMISE = ("자기주식취득결정", "자기주식취득신탁계약체결결정")
RESULT = ("자기주식취득결과보고서", "신탁계약해지결과보고서")
TERMINATE = ("자기주식취득신탁계약해지결정",)
CONFLICT = ("자기주식처분결정", "유상증자결정", "유무상증자결정", "전환사채권발행결정",
            "신주인수권부사채권발행결정", "교환사채권발행결정")

DART_URL = "https://opendart.fss.or.kr/api"
# 실전 서버 주소는 일부러 넣지 않았습니다. 이 대회는 모의투자만 허용합니다.
KIWOOM_URL = "https://mockapi.kiwoom.com"

SECRET_NAMES = ("DART_KEY", "KIWOOM_MOCK_APPKEY", "KIWOOM_MOCK_SECRET", "LLM_API_KEY")


class SetupError(Exception):
    """키나 설정이 빠졌을 때"""


def today():
    """한국 날짜. 다른 나라 시간으로 맞춰진 서버에서도 하루가 어긋나지 않게 합니다."""
    return datetime.now(KST).date()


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
