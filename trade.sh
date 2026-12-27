#!/bin/bash
# 모의투자 서버에 실제로 주문을 냅니다. 실전 계좌로는 연결되지 않습니다.
#   bash trade.sh test     1주를 샀다가 바로 팔아 보는 주문 시험(장중에만)
#   bash trade.sh          자동 매매 시작(평일 8시 20분 전에 켜고, 끄려면 Ctrl+C)
cd "$(dirname "$0")" || exit 1
[ -x .venv/bin/python ] || { echo "먼저 bash setup.sh를 실행해 주세요."; exit 1; }
export DRY_RUN=0 PYTHONUNBUFFERED=1
if [ "$1" = "test" ]; then
  { date "+%Y-%m-%d %H:%M"; .venv/bin/python -m gongsi trial; } 2>&1 | tee -a order_result.txt
  exit
fi
run=(.venv/bin/python -m gongsi run)
# 맥이 잠들지 않게 합니다. 덮개를 닫으면 잠들 수 있으니 열어 두세요.
if command -v caffeinate >/dev/null; then caffeinate -i "${run[@]}"; else "${run[@]}"; fi
