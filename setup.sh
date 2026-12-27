#!/bin/bash
# 설치, 키 입력, 연결 확인을 한 번에 합니다. 주문은 내지 않습니다.
#   bash setup.sh          처음 설치하거나 다시 확인할 때
#   bash setup.sh keys     키를 다시 넣을 때
cd "$(dirname "$0")" || exit 1

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
  echo "Python 3.9 이상이 필요합니다. https://www.python.org 에서 설치한 뒤 다시 실행해 주세요."
  exit 1
fi
if [ ! -x .venv/bin/python ]; then
  echo "처음 한 번만 필요한 준비를 합니다..."
  python3 -m venv .venv || exit 1
fi
.venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt || exit 1
[ -f .env ] || cp .env.example .env
chmod 600 .env

# 비어 있는 키만 묻습니다. 입력한 글자는 화면에 보이지 않습니다.
.venv/bin/python -m gongsi keys "$1" || exit 1

{
  date "+%Y-%m-%d %H:%M"
  .venv/bin/python -m gongsi check
  echo
  .venv/bin/python -m gongsi scan 7
} 2>&1 | tee check_result.txt
echo
echo "결과를 check_result.txt에 저장했습니다(키는 지우고 저장합니다)."
