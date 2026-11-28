#!/usr/bin/env python3
"""把榜单渲染成 Kindle 墨水屏友好的黑白屏保图。

目标机型（6 英寸、竖版）：
  paperwhite-6gen  Kindle Paperwhite 2 (2013)  758 x 1024  212 ppi
  paperwhite-7gen  Kindle Paperwhite 3 (2015) 1072 x 1448  300 ppi

设计约束：
  - 纯黑白 1-bit（无灰阶、无抖动），墨水屏上边缘最锐利，PNG 体积最小（约 8~13 KB）
  - 每行一条：排名 + 模型名 + 加权总分
  - 顶部标题/日期，底部来源与仓库地址
  - 字号随画布宽度等比缩放，两代机型观感一致

输出：data/kindle/cover-<型号>.png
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

ROWS = 12  # 屏保上展示的条目数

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

    # ---- 转 1-bit：阈值化，不抖动 ----
    img = img.point(lambda p: 0 if p < 165 else 255, mode="L")
    return img.convert("1", dither=Image.Dither.NONE)


def main() -> int:
    payload = json.loads((DATA_DIR / "leaderboard.json").read_text(encoding="utf-8"))
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for name, (w, h) in VARIANTS.items():
        img = render(w, h, payload)
        path = OUT_DIR / f"cover-{name}.png"
        img.save(path, format="PNG", optimize=True)
        print(f"{path.name:26s} {w}x{h}  {path.stat().st_size/1024:.1f} KB")

    print(f"共 {len(VARIANTS)} 张，输出目录 {OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
