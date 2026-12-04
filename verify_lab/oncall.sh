#!/usr/bin/env bash
# 裕刻值守独立核对实验室 · 日常入口
# 用法：./verify_lab/oncall.sh [daily|scenarios|campaign|exact|scale|replay ...]
set -euo pipefail
cd "$(dirname "$0")/.."
if [ "$#" -eq 0 ]; then
  exec python3 -m verify_lab daily
fi
exec python3 -m verify_lab "$@"
