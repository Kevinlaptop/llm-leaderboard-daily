#!/usr/bin/env python3
"""把榜单渲染成 Kindle 墨水屏友好的锁屏图。

目标机型（6 英寸、竖版）：
  paperwhite-6gen  Kindle Paperwhite 2 (2013)  758 x 1024  212 ppi
  paperwhite-7gen  Kindle Paperwhite 3 (2015) 1072 x 1448  300 ppi

为什么同一个画面要出三份文件
  Kindle 上的三条显示路径对格式要求完全不同，之前的 1-bit 图只有人手看没问题，
  设备侧一用就报错：

  cover-<型号>.png        1-bit，体积最小（8~13 KB），适合仓库预览/手动拷贝
  cover-<型号>-gray8.png  8-bit 灰度；`eips -g` 只吃这个格式，喂 1-bit 会报
                          "cannot open ... :8bit only" 并返回 1
  cover-<型号>-rgb.png    RGB；系统锁屏进程 blanket 走 Java 图形栈读图，
                          替换 /usr/share/blanket/screensaver/bg_ss*.png 时用它最稳

画面本身三份一致：纯黑白阈值化（无灰阶、无抖动），墨水屏上边缘最锐利。
  - 每行一条：排名 + 模型名 + 加权总分
  - 顶部标题/日期，底部来源与仓库地址
  - 字号随画布宽度等比缩放，两代机型观感一致
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT_DIR = DATA_DIR / "kindle"

VARIANTS = {
    "paperwhite-6gen": (758, 1024),
    "paperwhite-7gen": (1072, 1448),
}

ROWS = 12  # 锁屏上展示的条目数

FONT_CANDIDATES = [
    # Linux (GitHub Actions 装 fonts-noto-cjk 后在此)
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    # Windows 本地调试
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    # 兜底
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def load_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for path in FONT_CANDIDATES:
        if not Path(path).exists():
            continue
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    """超出宽度就截断加省略号，避免压到右侧分数。"""
    if draw.textlength(text, font=font) <= max_width:
        return text
    ell = "…"
    while text and draw.textlength(text + ell, font=font) > max_width:
        text = text[:-1]
    return text + ell


def render(width: int, height: int, payload: dict) -> Image.Image:
    """返回纯黑白的 L 模式画布（已阈值化，未降位到 1-bit）。"""
    scale = width / 758.0  # 以 6 代画布为基准等比缩放
    margin = int(28 * scale)

    rank_font = load_font(int(26 * scale), bold=True)
    title_font = load_font(int(46 * scale), bold=True)
    meta_font = load_font(int(20 * scale))
    foot_font = load_font(int(17 * scale))

    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)

    # ---- 顶部 ----
    y = margin
    draw.text((margin, y), "大模型综合榜 Top 12", font=title_font, fill=0)
    y += int(58 * scale)

    generated = payload.get("generated_at", "")[:10]
    weights = payload.get("weights") or {}
    w_aa = weights.get("aa", 0.8)
    w_ar = weights.get("arena", 0.2)
    meta = f"{generated}  AA {w_aa:.0%} + LMArena {w_ar:.0%}"
    draw.text((margin, y), meta, font=meta_font, fill=0)
    y += int(34 * scale)

    draw.line([(margin, y), (width - margin, y)], fill=0, width=max(2, int(3 * scale)))
    y += int(14 * scale)

    # ---- 列表 ----
    rows = payload["ranking"][:ROWS]
    row_h = int(56 * scale)
    score_col = width - margin - int(74 * scale)
    name_max = score_col - (margin + int(46 * scale) + int(17 * scale))

    for item in rows:
        rank = item["rank"]
        draw.text((margin, y + int(9 * scale)), f"{rank:>2}", font=rank_font, fill=0)

        name_x = margin + int(46 * scale)
        name = fit_text(draw, item["model"], rank_font, name_max)
        draw.text((name_x, y + int(9 * scale)), name, font=rank_font, fill=0)

        score = f"{item['composite']:.1f}"
        s_w = draw.textlength(score, font=rank_font)
        draw.text((width - margin - s_w, y + int(9 * scale)), score, font=rank_font, fill=0)

        y += row_h
        draw.line(
            [(margin, y - int(4 * scale)), (width - margin, y - int(4 * scale))],
            fill=190,
            width=max(1, int(2 * scale)),
        )

    # ---- 底部 ----
    foot_y = height - margin - int(74 * scale)
    draw.line(
        [(margin, foot_y - int(10 * scale)), (width - margin, foot_y - int(10 * scale))],
        fill=0,
        width=max(2, int(3 * scale)),
    )
    draw.text((margin, foot_y), "AA Intelligence Index + LMArena", font=foot_font, fill=0)
    draw.text(
        (margin, foot_y + int(26 * scale)),
        "github.com/Kevinlaptop/llm-leaderboard-daily",
        font=foot_font,
        fill=0,
    )

    # ---- 阈值化：不抖动，保持边缘锐利 ----
    return img.point(lambda p: 0 if p < 165 else 255, mode="L")


def save_variants(name: str, base: Image.Image) -> list[Path]:
    """同一画面落三份：1-bit / 8-bit 灰度 / RGB。"""
    targets = [
        (f"cover-{name}.png", base.convert("1", dither=Image.Dither.NONE)),
        (f"cover-{name}-gray8.png", base),
        (f"cover-{name}-rgb.png", base.convert("RGB")),
    ]
    written = []
    for filename, img in targets:
        path = OUT_DIR / filename
        img.save(path, format="PNG", optimize=True)
        written.append(path)
    return written


def main() -> int:
    payload = json.loads((DATA_DIR / "leaderboard.json").read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    total = 0
    for name, (w, h) in VARIANTS.items():
        base = render(w, h, payload)
        for path in save_variants(name, base):
            mode_note = {"1": "1-bit", "L": "8-bit", "RGB": "RGB"}.get(
                Image.open(path).mode, "?"
            )
            print(f"{path.name:34s} {w}x{h}  {mode_note:6s} {path.stat().st_size / 1024:5.1f} KB")
            total += 1

    print(f"共 {total} 个文件（{len(VARIANTS)} 机型 x 3 格式），输出目录 {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
