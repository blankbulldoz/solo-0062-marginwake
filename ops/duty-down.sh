#!/usr/bin/env bash
# 断连：主站短时不可达时启动降级值守入口。
#
# 用法：ops/duty-down.sh [--root DIR] [--mode recompute|download] [--port N]
#
# 前提：已用 ops/duty-enrol.sh 完成离线前登记（冻结本地副本、指定凭证、
# 锚点与确认水位）。本脚本只声明离线、启动只读值守入口，不修改副本。
set -euo pipefail

ROOT="${MARGINWAKE_DUTY_ROOT:-.marginwake/duty}"
MODE="recompute"
PORT="8737"

while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="$2"; shift 2 ;;
    --mode) MODE="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [ ! -f "$ROOT/ledger.json" ]; then
  echo "尚未登记值守目录：$ROOT。请先运行 ops/duty-enrol.sh。" >&2
  exit 1
fi

export PYTHONPATH="${PYTHONPATH:-$(pwd)}"
echo "以离线状态启动值守入口：根目录=$ROOT 模式=$MODE 端口=$PORT"
echo "当前放行与新封存均暂停；仅开放指定凭证的离线复查（recompute）或已存材料下载（download）。"
exec python3 -m marginwake.duty --root "$ROOT" --mode "$MODE" --port "$PORT" --offline
