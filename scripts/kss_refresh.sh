#!/bin/sh
# Kindle 端：刷新锁屏榜单图。
#
# 取哪一份：
#   cover-<型号>-rgb.png   -> /usr/share/blanket/screensaver/bg_ss00..19.png（系统锁屏）
#   cover-<型号>-gray8.png -> /mnt/us/system/leaderboard/cover-gray8.png（给 eips -g 用）
# 线上拿不到就退回机内缓存；都没有才失败退出。
#
# 用法：sh kss_refresh.sh [机型]
#   机型缺省时用 fbink -e 自动识别；识别不出来按 paperwhite-7gen 处理。
#
# 实测（PaperWhite 3, 5.16.2.1.1）：
#   eips 只吃 8-bit PNG（灰度或 RGB 皆可），喂 1-bit 会报 "can't fopen / 8bit only" 且返回 1
#   KOReader 自带的 fbink 那个构建带 Image=No，不能画图
#   所以锁屏必须走 blanket 换图，而不能只靠 eips 画完一走了之
set -u

BASE="https://raw.githubusercontent.com/Kevinlaptop/llm-leaderboard-daily/main/data/kindle"
CACHE="/mnt/us/system/leaderboard"
SLOTS="/usr/share/blanket/screensaver"
FBINK="/mnt/us/koreader/fbink"

mkdir -p "$CACHE"

# ---- 1) 认机型 ----
VARIANT="${1:-}"
if [ -z "$VARIANT" ] && [ -x "$FBINK" ]; then
  eval "$("$FBINK" -e 2>/dev/null)"
  case "${viewWidth:-}:${viewHeight:-}" in
    758:1024)  VARIANT="paperwhite-6gen" ;;
    1072:1448) VARIANT="paperwhite-7gen" ;;
  esac
fi
[ -z "$VARIANT" ] && VARIANT="paperwhite-7gen"

fetch() {  # fetch <远端文件名> <本地路径>
  _tmp="/tmp/.kss.$$"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --max-time 30 "$BASE/$1" -o "$_tmp" 2>/dev/null
  elif command -v wget >/dev/null 2>&1; then
    wget -q -T 30 -O "$_tmp" "$BASE/$1" 2>/dev/null
  fi
  if [ -s "$_tmp" ]; then
    mv "$_tmp" "$2"
    return 0
  fi
  rm -f "$_tmp" 2>/dev/null
  return 1
}

# ---- 2) 拉 RGB 版（锁屏用）----
M="$CACHE/screensaver.png"
if fetch "cover-$VARIANT-rgb.png" "$CACHE/cover-$VARIANT-rgb.png"; then
  cp "$CACHE/cover-$VARIANT-rgb.png" "$M"
  SRC="fresh"
elif [ -s "$M" ]; then
  SRC="cached"
elif fetch "cover-$VARIANT.png" "$CACHE/cover-$VARIANT.png"; then
  cp "$CACHE/cover-$VARIANT.png" "$M"
  SRC="cached-1bit"
else
  echo "fail: 线上拿不到，机内也没有可用图" >&2
  exit 1
fi

# ---- 3) 拉 8-bit 灰度版（eips 用，失败不影响锁屏）----
fetch "cover-$VARIANT-gray8.png" "$CACHE/cover-gray8.png" || true

# ---- 4) 铺满系统锁屏槽位 ----
if [ -w "$SLOTS" ]; then
  i=0
  while [ $i -lt 20 ]; do
    n=$(printf "%02d" $i)
    cp "$M" "$SLOTS/bg_ss$n.png" 2>/dev/null
    i=$((i + 1))
  done
  echo "ok: bg_ss00..19 <- $SRC ($VARIANT)"
else
  echo "warn: $SLOTS 不可写，只更新了缓存" >&2
  exit 2
fi
