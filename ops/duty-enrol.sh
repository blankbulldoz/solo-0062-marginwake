#!/usr/bin/env bash
# 离线前登记：在主站仍可读时冻结按工作区可读的指定凭证与水位证据。
#
# 用法：ops/duty-enrol.sh --plan PLAN.json --primary http://127.0.0.1:8736 \
#                        [--root DIR] [--mode recompute|download]
#
# PLAN.json 形如：
#   {"workspaces": [
#     {"id": "eastreach", "instance": "本地副本.sqlite",
#      "anchor_end": 60, "confirmed_end": 64, "latest_end": 64,
#      "vouchers": ["<已封存凭证摘要>"]}]}
#
# 登记会：
#   * 用 SQLite 备份接口把本地副本复制到值守目录；
#   * 记录主站实例标识；
#   * 从主站读取锚点（副本水位）报告、确认水位报告与最新报告摘要；
#   * 下载指定凭证原文及其摘要，供离线复查或只读下载。
set -euo pipefail

ROOT="${MARGINWAKE_DUTY_ROOT:-.marginwake/duty}"
MODE="recompute"
PLAN=""
PRIMARY=""

while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="$2"; shift 2 ;;
    --plan) PLAN="$2"; shift 2 ;;
    --primary) PRIMARY="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [ -z "$PLAN" ] || [ -z "$PRIMARY" ]; then
  echo "需要 --plan 与 --primary。" >&2
  exit 2
fi
if [ ! -f "$PLAN" ]; then
  echo "计划文件不存在：$PLAN" >&2
  exit 1
fi

mkdir -p "$ROOT"
export PYTHONPATH="${PYTHONPATH:-$(pwd)}"
python3 -m marginwake.duty_ops enrol --root "$ROOT" --plan "$PLAN" \
  --primary "$PRIMARY" --mode "$MODE"
