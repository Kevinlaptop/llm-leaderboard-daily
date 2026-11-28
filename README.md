# Daily LLM Leaderboard（每日大模型综合榜单）

每天定时（GitHub Actions，一天一次）抓取权威模型评测榜单，按权威性递减加权合成，
保留前 20 强，输出结构化数据（模型名 + 各源跑分 + 加权总分）并回存仓库；同时渲染两代
Kindle Paperwhite 的黑白屏保图。

## 目录结构

```
.
├── .github/workflows/daily-leaderboard.yml   # 定时流水线（cron 一天一次 + 手动触发）
├── scripts/fetch_leaderboard.py              # 抓取 / 归一化 / 加权 / 输出脚本
├── scripts/render_covers.py                  # 渲染 Kindle 黑白屏保图
├── scripts/kindle_pull_screensaver.sh        # Kindle 端拉取并上屏
├── requirements.txt                          # Python 依赖
└── data/
    ├── leaderboard.json                      # 结构化全量结果（主数据文件）
    ├── leaderboard.md                        # Markdown 表格（可读、可直接粘贴分享）
    ├── leaderboard.csv                       # 表格数据，便于二次导入
    └── kindle/
        ├── cover-paperwhite-6gen.png         # 758 x 1024，1-bit
        └── cover-paperwhite-7gen.png         # 1072 x 1448，1-bit
```

## 数据源与权重（按权威性递减）

| 源 ID | 榜单 | 权重 | 说明 |
| --- | --- | ---: | --- |
| `aa` | Artificial Analysis Intelligence Index v5.0 | 0.80 | 标准化自动基准聚合，客观技术能力 |
| `arena` | LMArena Chatbot Arena（Elo） | 0.20 | 用户匿名盲测投票，主观偏好 |

权重写在 `scripts/fetch_leaderboard.py` 的 `SOURCES` 中，可按需调整。

### 合成方法

1. 各源在**当期快照内**做 min-max 归一化到 0~100，消除量纲差异：
   - `aa_norm = (index − min) / (max − min) × 100`
   - `arena_norm = (elo − min) / (max − min) × 100`
2. 加权总分：
   - 两源齐备：`composite = 0.80 × aa_norm + 0.20 × arena_norm`
   - 缺 Arena：`coverage = aa-only`，权重在可用源内重新分配，**不凭空补分**。
3. 以 AA（主源）上榜模型为锚点，按 `composite` 降序取前 20；同分按 AA 指数排序。

> 注意：榜单为当期快照内的相对排名，跨日期不宜直接比较归一化分；原始分（AA 指数 / Elo）始终保留。

## 数据格式

### `data/leaderboard.json`

```json
{
  "generated_at": "2026-11-28T15:01:19+00:00",
  "sources": [
    {
      "id": "aa",
      "name": "Artificial Analysis Intelligence Index v5.0",
      "url": "https://www.datalearner.com/leaderboards/external/aa-quality-index",
      "weight": 0.8,
      "snapshot_date": "2026-11-14",
      "status": "ok",
      "error": null
    }
  ],
  "ranking": [
    {
      "rank": 2,
      "model": "Gemini 4 Carbon (high)",
      "slug": "gemini 4 carbon",
      "vendor": "Google DeepMind",
      "aa": { "name": "Gemini 4 Carbon (high)", "index": 60.0, "norm": 92.06 },
      "arena": { "name": "Gemini 4 Carbon (High)", "elo": 1527, "norm": 100.0 },
      "composite": 93.65,
      "coverage": "full"
    }
  ]
}
```

字段说明：

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `rank` | number | 综合排名（1~20） |
| `model` | string | 模型名（保留源站档位后缀，如 max/high/xhigh） |
| `slug` | string | 跨源匹配用的规范名（小写、去档位、去标点） |
| `vendor` | string | 开发厂商 |
| `aa.index` | number/null | AA Intelligence Index 原始指数 |
| `aa.norm` | number/null | AA 归一化分（0~100） |
| `arena.elo` | number/null | LMArena Elo 原始分；未匹配到为 `null` |
| `arena.norm` | number/null | Arena 归一化分（0~100） |
| `composite` | number | 加权总分（0~100） |
| `coverage` | `full` / `aa-only` | `full` 两源齐备；`aa-only` 仅 AA 有分 |
| `sources[].snapshot_date` | string/null | 源站快照日期；`status=failed` 时 `error` 记录原因 |

### `data/leaderboard.csv` 列

`rank, model, vendor, aa_index, aa_norm, arena_elo, arena_norm, composite, coverage`

## 本地运行

```bash
pip install -r requirements.txt
python scripts/fetch_leaderboard.py
python scripts/render_covers.py
```

产物写入 `data/`；任一源失败不阻断，两源全失败时退出码为 1（CI 会标红）。

## 定时与分发

- **定时**：`.github/workflows/daily-leaderboard.yml` 中 `cron: "0 15 * * *"`（UTC，一天一次），
  可在 Actions 页手动 `workflow_dispatch` 触发。
- **持久存储**：每日快照提交回仓库 `data/`，同时打包为 Actions 制品（保留 30 天）。

## Kindle 屏保（墨水屏友好）

每天随流水线生成纯黑白 1-bit PNG（无灰阶、无抖动，约 8~13 KB），机型对应：

| 机型 | 代 | 分辨率 | 文件 |
| --- | --- | --- | --- |
| Kindle Paperwhite 2（2013） | 第 6 代 | 758 × 1024（212 ppi） | `data/kindle/cover-paperwhite-6gen.png` |
| Kindle Paperwhite 3（2015） | 第 7 代 | 1072 × 1448（300 ppi） | `data/kindle/cover-paperwhite-7gen.png` |

> 两代都是 6 英寸竖屏。若你的机器其实是 PW4（2018，同样 1448×1072）或 PW5（2021，7 英寸），前者可直接用 7 代那张，后者需另加尺寸（改 `scripts/render_covers.py` 的 `VARIANTS`）。

拉取地址（可直接 curl，无需登录）：

```
https://raw.githubusercontent.com/Kevinlaptop/llm-leaderboard-daily/main/data/kindle/cover-paperwhite-6gen.png
https://raw.githubusercontent.com/Kevinlaptop/llm-leaderboard-daily/main/data/kindle/cover-paperwhite-7gen.png
```

机端脚本 `scripts/kindle_pull_screensaver.sh`：

```sh
sh kindle_pull_screensaver.sh paperwhite-6gen        # 只下载到 /mnt/us/system/leaderboard/
sh kindle_pull_screensaver.sh paperwhite-7gen --now  # 下载并立即用 eips 刷到屏幕
```

刷新方式取决于你的越狱环境，下面三种按实际可用性取舍：

1. `eips` 立即上屏：上面的 `--now`，适合手动或开机脚本调用。
2. cron：busybox 环境如带 cron，可写 `/etc/cron.d/leaderboard` 每小时探测一次（内容不变时重复下载也无害）。
3. 屏保替换类插件（Screensaver/KUAL 扩展、KOReader）：脚本已把图片同步到它检测到的目录（仅当目录存在时），插件自己按周期刷新即可。

> 注意：屏保替换的具体路径和触发机制因固件与插件而异，脚本只做「下载 + 尽力同步 + 可选上屏」，不会改动系统文件；若插件目录不在上面两个候选路径中，把它加进脚本的 `for d in ...` 列表即可。

### 关于 coppy.it / textdrop.sh 临时粘贴站

这两个站适合短文本临时分享，但**未纳入 CI 自动上传**，原因：

- 两者都在浏览器内完成处理（textdrop.sh 为 AES-256-GCM 端侧加密，密钥只在 URL fragment），
  公开文档未提供无头脚本可直接调用的请求体结构；强行猜接口属于不可靠实现。
- 内容仅存活约 3 天（coppy.it 为闲置 3 天、被反复打开会顺延；textdrop.sh 可选 3 天），
  不适合作为每日归档。

需要临时分发时，手动打开 `data/leaderboard.md` 粘贴即可：

| 站点 | 上传上限 | 过期 | 适用 |
| --- | --- | --- | --- |
| coppy.it | 20 KB | 闲置 3 天 | 小段文本、提示词、链接串 |
| textdrop.sh | 5 MB | 可选 1 小时~30 天（默认可选 3 天） | Markdown、代码片段，支持端侧加密 |

## 已知限制

- Arena 镜像部分行由前端水合渲染，无头请求可能缺个别模型；缺分模型标记 `aa-only`，不补分。
- 跨源模型名按规范 slug 模糊匹配，档位词（max/high/xhigh 等）已忽略；仍可能有少量未命中。
- 所有分数均来自上述公开源快照，未做人工校准；如源站改版导致解析失败，请检查 `scripts/fetch_leaderboard.py` 的选择器。
