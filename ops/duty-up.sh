#!/usr/bin/env bash
# 重联：主站端口恢复后逐工作区证明，再恢复实时放行与封存。
#
# 用法：ops/duty-up.sh --url http://127.0.0.1:8737 --primary http://127.0.0.1:8736 \
#                      [--confirm-latest]
#
# 步骤：
#   1. 探测主站实例标识，进入核对（不会直接放行）。
#   2. 逐工作区核对锚点、确认水位、指定凭证与本地副本锚点。
#   3. 如仍因“最近确认水位未复核”而暂停，用 --confirm-latest 复核主站当前
#      水位后重跑核对。
#
# 只有核对通过、且主站当前裁决为放行的工作区恢复实时放行；其余工作区
# 保持暂停，并列出恢复所需证据。旧实例、回退水位、凭证缺失一律保持暂停。
set -euo pipefail

URL=""
PRIMARY=""
CONFIRM_LATEST="0"

while [ $# -gt 0 ]; do
  case "$1" in
    --url) URL="$2"; shift 2 ;;
    --primary) PRIMARY="$2"; shift 2 ;;
    --confirm-latest) CONFIRM_LATEST="1"; shift ;;
    -h|--help) sed -n '2,16p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [ -z "$URL" ] || [ -z "$PRIMARY" ]; then
  echo "需要 --url 与 --primary。" >&2
  exit 2
fi

export PYTHONPATH="${PYTHONPATH:-$(pwd)}"
OPS="python3 -m marginwake.duty_ops"

echo "① 探测主站 $PRIMARY，进入核对"
$OPS up --url "$URL" --primary "$PRIMARY" || exit 1

echo
if [ "$CONFIRM_LATEST" = "1" ]; then
  echo "② 复核过期的确认水位并重跑核对"
  $OPS recover --url "$URL" || exit 1
else
  echo "若输出仍有 confirmed_watermark_stale，说明最近确认水位尚未复核。"
  echo "复核后再运行：$0 --url $URL --primary $PRIMARY --confirm-latest"
  echo
  echo "② 逐工作区核对结果"
  $OPS reconcile --url "$URL" || exit 1
fi

echo
echo "③ 当前值守视图"
$OPS status --url "$URL"
