#!/usr/bin/env python3
"""每日大模型榜单聚合器（权威源加权，取前 20）。

数据源（按权威性递减，权重可在 SOURCES 中调整）：
  aa     Artificial Analysis Intelligence Index v5.0  权重 0.80
  arena  LMArena Chatbot Arena（用户盲测 Elo）        权重 0.20

输出：
  data/leaderboard.json   结构化全量结果（含原始分、归一化分、加权总分、来源快照日期）
  data/leaderboard.md      可读 Markdown 表格
  data/leaderboard.csv     表格数据，便于二次导入

说明：
  - 各源分数先在当期快照内做 min-max 归一化到 0~100，再加权合成，避免量纲不一致。
  - 仅在 AA（主源）上榜的模型进入旗舰前 20；缺 Arena 分数的模型标记 coverage=aa-only，
    其权重按可用源重新分配，不凭空补分。
  - 任一源抓取失败不阻断流程；两个源都失败时以退出码 1 结束，便于 Actions 报警。
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"

SOURCES: Dict[str, Dict[str, object]] = {
    "aa": {
        "name": "Artificial Analysis Intelligence Index v5.0",
        "url": "https://www.datalearner.com/leaderboards/external/aa-quality-index",
        "weight": 0.80,
    },
    "arena": {
        "name": "LMArena Chatbot Arena (Elo)",
        "url": "https://nav.jiamingai.cn/llm-rank",
        "weight": 0.20,
    },
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    )
}

# 匹配跨源模型名时忽略的渲染/参数档位词
QUALIFIER_TOKENS = {
    "max", "high", "xhigh", "medium", "low", "min", "full",
    "preview", "reasoning", "thinking", "chat", "20260210", "20250929",
}

TOP_N = 20
REQUEST_TIMEOUT = 20


def fetch_text(url: str) -> str:
    resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def normalize_slug(name: str) -> str:
    """生成跨源匹配用的规范 slug：小写、去括号档位、去参数词、去标点。"""
    s = html.unescape(name).lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9.\- ]", " ", s)
    tokens = [t for t in s.split() if t not in QUALIFIER_TOKENS]
    return " ".join(tokens).strip()


def _clean_name(text: str) -> str:
    """去掉徽章/副行残留：更多成绩、暂未关联等中文注解及尾随厂商词。"""
    text = html.unescape(text)
    for cut in ("更多成绩", "暂未关联"):
        text = text.split(cut)[0]
    return re.sub(r"\s+", " ", text).strip()


def parse_aa(page: str) -> tuple[List[dict], Optional[str]]:
    soup = BeautifulSoup(page, "html.parser")
    rows: List[dict] = []
    for tr in soup.find_all("tr")[1:]:
        td = tr.find_all("td")
        if len(td) < 3:
            continue
        name_cell = td[1]
        # 模型名在加粗主标题 span 内；单元格其余文字是徽章（更多成绩/暂未关联）和厂商副行，
        # 不能用整格 get_text 拼，否则中文注解会混进模型名。
        name_span = name_cell.find("span", class_="truncate font-medium text-slate-900")
        if name_span is not None:
            raw_name = name_span.get_text(" ", strip=True)
        else:
            raw_name = _clean_name(name_cell.get_text(" ", strip=True))
        raw_name = _clean_name(raw_name)
        score_text = td[2].get_text(" ", strip=True)
        vendor = td[3].get_text(" ", strip=True) if len(td) > 3 else ""
        m = re.search(r"-?\d+(?:\.\d+)?", score_text)
        if not raw_name or not m:
            continue
        rows.append(
            {
                "name": raw_name,
                "vendor": vendor,
                "index": float(m.group()),
                "slug": normalize_slug(raw_name),
            }
        )
    date_m = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", page)
    snapshot = (
        f"{date_m.group(1)}-{int(date_m.group(2)):02d}-{int(date_m.group(3)):02d}"
        if date_m
        else None
    )
    return rows, snapshot


def parse_arena(page: str) -> tuple[List[dict], Optional[str]]:
    soup = BeautifulSoup(page, "html.parser")
    rows: List[dict] = []
    for tr in soup.find_all("tr")[1:]:
        td = tr.find_all("td")
        if len(td) < 4:
            continue
        name = td[1].get_text(" ", strip=True)
        vendor = td[2].get_text(" ", strip=True)
        elo_text = td[3].get_text(" ", strip=True)
        m = re.search(r"\d{3,4}", elo_text)
        if not name or not m:
            continue
        rows.append(
            {
                "name": name,
                "vendor": vendor,
                "elo": int(m.group()),
                "slug": normalize_slug(name),
            }
        )
    date_m = re.search(r"(20\d{2}-\d{2}-\d{2})", page)
    snapshot = date_m.group(1) if date_m else None
    return rows, snapshot


def min_max_norm(values: List[float]) -> Dict[float, float]:
    """把一组原始分 min-max 映射到 0~100；极值相同时统一给 100。"""
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return {v: 100.0 for v in values}
    return {v: round((v - lo) / (hi - lo) * 100, 2) for v in values}


def build_ranking(
    aa_rows: List[dict],
    arena_rows: List[dict],
) -> List[dict]:
    arena_by_slug = {r["slug"]: r for r in arena_rows if r["slug"]}

    aa_norm = min_max_norm([r["index"] for r in aa_rows]) if aa_rows else {}
    arena_norm = min_max_norm([float(r["elo"]) for r in arena_rows]) if arena_rows else {}

    w_aa = float(SOURCES["aa"]["weight"])
    w_arena = float(SOURCES["arena"]["weight"])

    ranking: List[dict] = []
    for r in aa_rows:
        aa_n = aa_norm.get(r["index"])
        arena = arena_by_slug.get(r["slug"])
        if arena is not None:
            ar_n = arena_norm.get(float(arena["elo"]))
            composite = round(w_aa * aa_n + w_arena * ar_n, 2)
            coverage = "full"
            arena_block = {
                "name": arena["name"],
                "elo": arena["elo"],
                "norm": ar_n,
            }
        else:
            # 缺 Arena：权重在可用源内部重新归一，不补分
            composite = round(aa_n, 2)
            coverage = "aa-only"
            arena_block = None

        ranking.append(
            {
                "model": r["name"],
                "slug": r["slug"],
                "vendor": r["vendor"],
                "aa": {"name": r["name"], "index": r["index"], "norm": aa_n},
                "arena": arena_block,
                "composite": composite,
                "coverage": coverage,
            }
        )

    ranking.sort(key=lambda x: (-x["composite"], -x["aa"]["index"]))
    for i, item in enumerate(ranking[:TOP_N], start=1):
        item["rank"] = i
    return ranking[:TOP_N]


def write_outputs(ranking: List[dict], meta: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    payload = {"generated_at": meta["generated_at"], "sources": meta["sources"], "ranking": ranking}
    (DATA_DIR / "leaderboard.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    headers = [
        "rank", "model", "vendor", "aa_index", "aa_norm",
        "arena_elo", "arena_norm", "composite", "coverage",
    ]
    with (DATA_DIR / "leaderboard.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for r in ranking:
            writer.writerow(
                [
                    r["rank"], r["model"], r["vendor"],
                    r["aa"]["index"], r["aa"]["norm"],
                    r["arena"]["elo"] if r["arena"] else "",
                    r["arena"]["norm"] if r["arena"] else "",
                    r["composite"], r["coverage"],
                ]
            )

    lines = [
        f"# 每日大模型综合榜单（Top {TOP_N}）",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- 权重：AA Intelligence Index {meta['weights']['aa']:.0%} / LMArena Elo {meta['weights']['arena']:.0%}",
        "",
        "| 排名 | 模型 | 厂商 | AA 指数 | AA 归一 | Arena Elo | Arena 归一 | 加权总分 | 覆盖 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for r in ranking:
        lines.append(
            "| {rank} | {model} | {vendor} | {aa_idx} | {aa_n} | {elo} | {ar_n} | {comp} | {cov} |".format(
                rank=r["rank"], model=r["model"], vendor=r["vendor"],
                aa_idx=r["aa"]["index"], aa_n=r["aa"]["norm"],
                elo=r["arena"]["elo"] if r["arena"] else "—",
                ar_n=r["arena"]["norm"] if r["arena"] else "—",
                comp=r["composite"], cov=r["coverage"],
            )
        )
    (DATA_DIR / "leaderboard.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    meta: dict = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "weights": {k: v["weight"] for k, v in SOURCES.items()},
        "sources": [],
    }

    aa_rows: List[dict] = []
    arena_rows: List[dict] = []

    for key, cfg in SOURCES.items():
        source_meta = {
            "id": key,
            "name": cfg["name"],
            "url": cfg["url"],
            "weight": cfg["weight"],
            "snapshot_date": None,
            "status": "ok",
            "error": None,
        }
        try:
            page = fetch_text(str(cfg["url"]))
            if key == "aa":
                aa_rows, snapshot = parse_aa(page)
            else:
                arena_rows, snapshot = parse_arena(page)
            source_meta["snapshot_date"] = snapshot
        except Exception as exc:  # noqa: BLE001 - 单源失败不阻断
            source_meta["status"] = "failed"
            source_meta["error"] = f"{type(exc).__name__}: {exc}"
        meta["sources"].append(source_meta)

    if not aa_rows and not arena_rows:
        print("ERROR: 两个数据源均抓取失败，未生成榜单。", file=sys.stderr)
        return 1

    ranking = build_ranking(aa_rows, arena_rows)
    write_outputs(ranking, meta)

    print(f"已生成 Top {len(ranking)} 榜单 -> {DATA_DIR}")
    for r in ranking[:5]:
        print(f"  #{r['rank']} {r['model']}  composite={r['composite']}  ({r['coverage']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
