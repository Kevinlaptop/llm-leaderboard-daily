#!/usr/bin/env python3
"""每日大模型榜单聚合器（权威源加权，输出标准 JSON）。

数据源：
  aa     Artificial Analysis Intelligence Index v5.0  权重 0.80
  arena  LMArena Chatbot Arena（用户盲测 Elo）        权重 0.20

输出（供其他程序消费，字段见 schema/leaderboard.schema.json）：
  data/leaderboard.json   schema_version 1.0 的标准结果
  data/leaderboard.csv    表格数据，便于二次导入
  data/leaderboard.md     可读 Markdown 表格

设计要点：
  - 表格列按**表头文字**定位，而不是写死 td 下标；镜像站改版只加列不会打挂。
  - 各源分数在当期快照内 min-max 归一化到 0~100 后加权合成，避免量纲不一致。
  - 主源（AA）为空视为抓取失败：不写文件、退出码 1，保住上一份好数据。
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DIAG_DIR = ROOT / "diagnostics"

SCHEMA_VERSION = "1.0"
SCHEMA_URL = (
    "https://raw.githubusercontent.com/Kevinlaptop/llm-leaderboard-daily/"
    "main/schema/leaderboard.schema.json"
)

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

# 表头别名 -> 逻辑列。镜像站改文案时改这里即可。
COLUMN_ALIASES = {
    "rank": ("排名",),
    "model": ("模型", "型号"),
    "vendor": ("厂商", "开发方", "开发者", "公司"),
    "score": ("智能指数", "Elo 评分", "Elo评分", "评分", "分数"),
    "release_date": ("发布日期",),
    "openness": ("开源状态",),
}

# 跨源匹配模型名时忽略的渲染/参数档位词
QUALIFIER_TOKENS = {
    "max", "high", "xhigh", "medium", "low", "min", "full",
    "preview", "reasoning", "thinking", "chat",
}

TOP_N = 20
CONNECT_TIMEOUT = 10
READ_TIMEOUT = 30
MAX_FETCH_RETRIES = 4
MIN_AA_ROWS = 10
MIN_ARENA_ROWS = 10
MAX_DIAG_HTML_CHARS = 2_000_000


def build_session() -> requests.Session:
    """带指数退避的会话；GitHub Runner 偶发限流、5xx 和断连时自动重试。"""
    retry = Retry(
        total=MAX_FETCH_RETRIES,
        connect=MAX_FETCH_RETRIES,
        read=MAX_FETCH_RETRIES,
        status=MAX_FETCH_RETRIES,
        backoff_factor=1.6,
        status_forcelist=(408, 429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=4, pool_maxsize=4)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update(HEADERS)
    return session


def fetch_text(url: str, session: Optional[requests.Session] = None) -> str:
    client = session or requests
    resp = client.get(url, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
    resp.raise_for_status()
    resp.encoding = resp.apparent_encoding or "utf-8"

    page = resp.text or ""
    if len(page.strip()) < 500:
        raise RuntimeError(f"响应内容过短（{len(page)} 字符），可能是限流页或错误页")
    if "<table" not in page.lower():
        raise RuntimeError("响应中没有表格，可能遇到风控页、验证码页或前端渲染改版")
    return page


def normalize_slug(name: str) -> str:
    """跨源匹配用的规范 slug：小写、去括号档位、去参数词、去标点。"""
    s = html.unescape(name).lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9.\- ]", " ", s)
    tokens = [t for t in s.split() if t not in QUALIFIER_TOKENS]
    return " ".join(tokens).strip()


def model_id_of(name: str) -> str:
    """稳定的机读 id：claude-fable-5.2 / gemini-4-neon，用于跨库 join。"""
    s = html.unescape(name).lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = re.sub(r"[^a-z0-9.\- ]", " ", s)
    tokens = [t for t in s.split() if t not in QUALIFIER_TOKENS]
    return "-".join(tokens).strip("-")


def _clean_name(text: str) -> str:
    """去掉徽章/副行残留：更多成绩、暂未关联等中文注解。"""
    text = html.unescape(text)
    for cut in ("更多成绩", "暂未关联"):
        text = text.split(cut)[0]
    return re.sub(r"\s+", " ", text).strip()


def map_columns(header_tr) -> Dict[str, int]:
    """读表头，返回 逻辑列名 -> 单元格下标。列顺序变了也能对上。"""
    labels = [c.get_text(" ", strip=True) for c in header_tr.find_all(["th", "td"])]
    mapping: Dict[str, int] = {}
    for idx, label in enumerate(labels):
        for logical, aliases in COLUMN_ALIASES.items():
            if logical in mapping:
                continue
            if any(a in label for a in aliases):
                mapping[logical] = idx
                break
    return mapping


def cell(td, mapping: Dict[str, int], key: str) -> str:
    idx = mapping.get(key)
    if idx is None or idx >= len(td):
        return ""
    return td[idx].get_text(" ", strip=True)


def locate_header(trs, required: Tuple[str, ...]) -> Tuple[int, Dict[str, int]]:
    """在多个 table 中找真正的榜单表头，避免页面布局表的第一个 tr 被误判。"""
    best_idx = -1
    best_mapping: Dict[str, int] = {}
    best_score = -1

    for idx, tr in enumerate(trs):
        mapping = map_columns(tr)
        if any(key not in mapping for key in required):
            continue

        next_cell_count = 0
        for nxt in trs[idx + 1:idx + 4]:
            tds = nxt.find_all("td")
            if tds:
                next_cell_count = len(tds)
                break

        score = next_cell_count * 10 + len(mapping)
        if score > best_score:
            best_idx = idx
            best_mapping = mapping
            best_score = score

    return best_idx, best_mapping


def header_preview(trs, limit: int = 5) -> List[List[str]]:
    previews = []
    for tr in trs[:limit]:
        labels = [c.get_text(" ", strip=True) for c in tr.find_all(["th", "td"])]
        if labels:
            previews.append(labels)
    return previews


def blank_to_none(text: str) -> Optional[str]:
    """表格里的占位符（— / - / 空）统一成 null，别让下游把破折号当数据。"""
    t = (text or "").strip()
    return None if t in ("", "—", "-", "－", "暂无", "N/A") else t


def parse_aa(page: str) -> tuple[List[dict], Optional[str]]:
    soup = BeautifulSoup(page, "html.parser")
    trs = soup.find_all("tr")
    if not trs:
        raise RuntimeError("AA 页面没有任何表格行")

    header_idx, mapping = locate_header(trs, ("model", "score"))
    if header_idx < 0:
        raise RuntimeError(f"AA 表头无法识别：{header_preview(trs)}")

    rows: List[dict] = []
    for tr in trs[header_idx + 1:]:
        td = tr.find_all("td")
        if len(td) <= max(mapping.values()):
            continue

        # 模型名优先取 <a> 文本（天然不含徽章），档位取带“推理档位”title 的角标
        cell_node = td[mapping["model"]]
        link = cell_node.find("a")
        base_name = _clean_name(
            link.get_text(" ", strip=True) if link else cell_node.get_text(" ", strip=True)
        )
        tier = ""
        badge = cell_node.find("span", attrs={"title": re.compile("推理档位|评测配置")})
        if badge is not None:
            tier = badge.get_text(" ", strip=True)
        name = f"{base_name} ({tier})" if tier and "(" not in base_name else base_name

        m = re.search(r"-?\d+(?:\.\d+)?", cell(td, mapping, "score"))
        if not base_name or not m:
            continue

        rows.append(
            {
                "name": name,
                "vendor": cell(td, mapping, "vendor"),
                "index": float(m.group()),
                "release_date": blank_to_none(cell(td, mapping, "release_date")),
                "open_weights": blank_to_none(cell(td, mapping, "openness")),
                "slug": normalize_slug(name),
            }
        )

    if len(rows) < MIN_AA_ROWS:
        raise RuntimeError(f"AA 有效数据行过少：仅解析出 {len(rows)} 行，疑似页面结构变化")

    date_m = re.search(r"(20\d{2})年(\d{1,2})月(\d{1,2})日", page)
    snapshot = (
        f"{date_m.group(1)}-{int(date_m.group(2)):02d}-{int(date_m.group(3)):02d}"
        if date_m
        else None
    )
    return rows, snapshot


def parse_arena(page: str) -> tuple[List[dict], Optional[str]]:
    soup = BeautifulSoup(page, "html.parser")
    trs = soup.find_all("tr")
    if not trs:
        raise RuntimeError("Arena 页面没有任何表格行")

    header_idx, mapping = locate_header(trs, ("model", "score"))
    if header_idx < 0:
        raise RuntimeError(f"Arena 表头无法识别：{header_preview(trs)}")

    rows: List[dict] = []
    for tr in trs[header_idx + 1:]:
        td = tr.find_all("td")
        if len(td) <= max(mapping.values()):
            continue
        name = _clean_name(cell(td, mapping, "model"))
        m = re.search(r"\d{3,4}", cell(td, mapping, "score"))
        if not name or not m:
            continue
        rows.append(
            {
                "name": name,
                "vendor": cell(td, mapping, "vendor"),
                "elo": int(m.group()),
                "slug": normalize_slug(name),
            }
        )

    if len(rows) < MIN_ARENA_ROWS:
        raise RuntimeError(f"Arena 有效数据行过少：仅解析出 {len(rows)} 行，疑似页面结构变化")

    date_m = re.search(r"(20\d{2}-\d{2}-\d{2})", page)
    snapshot = date_m.group(1) if date_m else None
    return rows, snapshot


def min_max_norm(values: List[float]) -> Dict[float, float]:
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return {v: 100.0 for v in values}
    return {v: round((v - lo) / (hi - lo) * 100, 2) for v in values}


def build_ranking(aa_rows: List[dict], arena_rows: List[dict]) -> List[dict]:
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
            score = round(w_aa * aa_n + w_arena * ar_n, 2)
            coverage = "full"
            arena_block = {"elo": arena["elo"], "norm": ar_n}
        else:
            score = round(aa_n, 2)
            coverage = "aa-only"
            arena_block = None

        ranking.append(
            {
                "rank": None,  # 排序后回填
                "model": r["name"],
                "model_id": model_id_of(r["name"]),
                "vendor": r["vendor"],
                "score": score,
                "composite": score,  # 兼容旧字段，恒等于 score
                "coverage": coverage,
                "aa": {"index": r["index"], "norm": aa_n},
                "arena": arena_block,
                "release_date": r.get("release_date"),
                "open_weights": r.get("open_weights"),
            }
        )

    ranking.sort(key=lambda x: (-x["score"], -x["aa"]["index"]))
    for i, item in enumerate(ranking[:TOP_N], start=1):
        item["rank"] = i
    return ranking[:TOP_N]


def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """同目录临时文件落盘后替换，避免 Actions 中断时留下半个 JSON/CSV。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with open(fd, "w", encoding=encoding, newline="") as f:
            f.write(content)
        Path(tmp_name).replace(path)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def write_outputs(ranking: List[dict], meta: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    payload = {
        "schema": SCHEMA_URL,
        "schema_version": SCHEMA_VERSION,
        "generated_at": meta["generated_at"],
        "ranking_count": len(ranking),
        "weights": meta["weights"],
        "sources": meta["sources"],
        "ranking": ranking,
    }
    atomic_write_text(
        DATA_DIR / "leaderboard.json",
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    )

    headers = [
        "rank", "model", "model_id", "vendor", "score",
        "aa_index", "aa_norm", "arena_elo", "arena_norm", "coverage",
    ]
    csv_buffer = io.StringIO()
    writer = csv.writer(csv_buffer)
    writer.writerow(headers)
    for r in ranking:
        writer.writerow([
            r["rank"], r["model"], r["model_id"], r["vendor"], r["score"],
            r["aa"]["index"], r["aa"]["norm"],
            r["arena"]["elo"] if r["arena"] else "",
            r["arena"]["norm"] if r["arena"] else "",
            r["coverage"],
        ])
    atomic_write_text(DATA_DIR / "leaderboard.csv", csv_buffer.getvalue(), "utf-8-sig")

    lines = [
        f"# 每日大模型综合榜单（Top {TOP_N}）",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- 权重：AA Intelligence Index {meta['weights']['aa']:.0%} / LMArena Elo {meta['weights']['arena']:.0%}",
        "",
        "| 排名 | 模型 | 厂商 | AA 指数 | Arena Elo | 加权分 | 覆盖 |",
        "| --- | --- | --- | ---: | ---: | ---: | --- |",
    ]
    for r in ranking:
        lines.append(
            "| {rank} | {model} | {vendor} | {aa} | {elo} | {score} | {cov} |".format(
                rank=r["rank"], model=r["model"], vendor=r["vendor"],
                aa=r["aa"]["index"],
                elo=r["arena"]["elo"] if r["arena"] else "—",
                score=r["score"], cov=r["coverage"],
            )
        )
    atomic_write_text(DATA_DIR / "leaderboard.md", "\n".join(lines) + "\n")


def save_failure_snapshot(source_id: str, exc: Exception, page: str = "") -> Optional[Path]:
    """把失败页面落到 diagnostics/，由 Actions artifact 带走，不提交到 data/。"""
    try:
        content = page or ""
        response = getattr(exc, "response", None)
        if not content and response is not None:
            content = getattr(response, "text", "") or ""

        DIAG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        base = DIAG_DIR / f"{source_id}-{stamp}"

        if content:
            atomic_write_text(
                base.with_suffix(".html"),
                content[:MAX_DIAG_HTML_CHARS],
                encoding="utf-8",
            )

        detail = {
            "source": source_id,
            "time": stamp,
            "error_type": type(exc).__name__,
            "error": str(exc),
            "status_code": getattr(response, "status_code", None),
            "url": str(response.url) if response is not None and getattr(response, "url", None) else None,
        }
        atomic_write_text(base.with_suffix(".json"), json.dumps(detail, ensure_ascii=False, indent=2))
        return base
    except Exception:  # noqa: BLE001 - 诊断失败不能覆盖原始抓取异常
        return None


def main() -> int:
    meta: dict = {
        "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "weights": {k: v["weight"] for k, v in SOURCES.items()},
        "sources": [],
    }

    aa_rows: List[dict] = []
    arena_rows: List[dict] = []
    session = build_session()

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
        page = ""
        try:
            page = fetch_text(str(cfg["url"]), session)
            if key == "aa":
                aa_rows, snapshot = parse_aa(page)
            else:
                arena_rows, snapshot = parse_arena(page)
            source_meta["snapshot_date"] = snapshot
            if not (aa_rows if key == "aa" else arena_rows):
                source_meta["status"] = "empty"
                source_meta["error"] = "页面能打开但没解析出任何行（多半是镜像改版）"
        except Exception as exc:  # noqa: BLE001 - 单源失败不阻断 Arena，但 AA 会在下面终止
            source_meta["status"] = "failed"
            source_meta["error"] = f"{type(exc).__name__}: {exc}"
            diag_path = save_failure_snapshot(key, exc, page)
            if diag_path is not None:
                print(f"诊断快照：{diag_path}", file=sys.stderr)
        meta["sources"].append(source_meta)

    aa_meta = next((s for s in meta["sources"] if s["id"] == "aa"), None)
    arena_meta = next((s for s in meta["sources"] if s["id"] == "arena"), None)

    if arena_meta and arena_meta["status"] != "ok":
        print(
            f"::warning title=Arena source degraded::{arena_meta['status']}: {arena_meta['error']}",
            file=sys.stderr,
        )

    # 主源为空时榜单没有意义：直接失败，保留仓库上一份好数据
    if not aa_rows:
        detail = aa_meta["error"] if aa_meta else "unknown error"
        print(f"::error title=AA source failed::{detail}", file=sys.stderr)
        print("ERROR: AA 主源没有解析出数据，本次不写文件（避免空榜覆盖）。", file=sys.stderr)
        return 1

    ranking = build_ranking(aa_rows, arena_rows)
    if not ranking:
        print("ERROR: 榜单为空，本次不写文件。", file=sys.stderr)
        return 1

    write_outputs(ranking, meta)

    print(f"已生成 Top {len(ranking)} 榜单 -> {DATA_DIR}")
    for r in ranking[:5]:
        print(f"  #{r['rank']} {r['model']}  score={r['score']}  ({r['coverage']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
