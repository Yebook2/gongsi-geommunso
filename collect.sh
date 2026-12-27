#!/bin/bash
# 과거 공시를 모읍니다. 받는 동안 맥이 잠들지 않게 하고, 주문은 내지 않습니다.
cd "$(dirname "$0")" || exit 1
run=(.venv/bin/python -m gongsi collect)
if command -v caffeinate >/dev/null; then caffeinate -i "${run[@]}"; else "${run[@]}"; fi
