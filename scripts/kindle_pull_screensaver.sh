#!/bin/sh
# Kindle（越狱）机端：拉取最新榜单黑白屏保，并可立即刷新屏幕。
#
# 用法：
#   sh kindle_pull_screensaver.sh paperwhite-6gen           # 只下载
#   sh kindle_pull_screensaver.sh paperwhite-7gen --now     # 下载并立刻显示
#
# 机型对应：
#   paperwhite-6gen  Kindle Paperwhite 2 (2013)  758x1024
#   paperwhite-7gen  Kindle Paperwhite 3 (2015) 1072x1448
set -u

DEVICE="${1:-paperwhite-6gen}"
NOW="${2:-}"
BASE="https://raw.githubusercontent.com/Kevinlaptop/llm-leaderboard-daily/main/data/kindle"
NAME="cover-${DEVICE}.png"
DEST="/mnt/us/system/leaderboard"
TMP="/tmp/${NAME}.tmp"

mkdir -p "$DEST" 2>/dev/null

if command -v curl >/dev/null 2>&1; then
  curl -fsSL --max-time 25 "$BASE/$NAME" -o "$TMP" || exit 1
else
  wget -q -T 25 -O "$TMP" "$BASE/$NAME" || exit 1
fi

[ -s "$TMP" ] || exit 1
mv "$TMP" "$DEST/$NAME"

# 若机器上已装屏保替换类工具（目录存在才写，不乱建目录）
for d in /mnt/us/system/screensavers /mnt/us/screensaver; do
  if [ -d "$d" ]; then
    cp "$DEST/$NAME" "$d/cover.png"
  fi
done

# 立即上屏（eips 需 root，Kindle 固件自带）
if [ "$NOW" = "--now" ] && command -v eips >/dev/null 2>&1; then
  eips -g "$DEST/$NAME"
fi

echo "ok: $DEST/$NAME"
