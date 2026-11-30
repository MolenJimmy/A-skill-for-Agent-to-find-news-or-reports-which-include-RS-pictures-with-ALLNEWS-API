# remote-sensing-news

一个面向 AI Agent 的技能（skill）：用 [ALLNewsAPI](https://allnewsapi.com) 付费 Search 接口按日期获取新闻，经**两级筛查**找出配图为**遥感影像**（卫星/正射传感器影像）或**可定位地理影像**（航拍/俯拍/街景等可判断拍摄位置的照片）的报道，按类别归档完整正文 + 全部合格图片。

设计目标是让 AI 编程代理（Claude Code / Trae / Cursor 等）来驱动：agent 阅读 `SKILL.md`，逐次调用自带抓取脚本（一次调用 = 一次 API 请求），并由 agent 自己完成文本筛查与图像确证判定。

## 它做什么

给定日期范围，流水线**按天串行**执行（当天完整闭环后才进入下一天）：

1. **获取（全量日扫）** — 把每天的全库文章逐页（每请求 20 条）拉进 JSONL 缓存。默认不做关键词预筛，信号词只出现在正文中的候选也不会漏。
2. **文本筛查** — STRONG / NEGATIVE 双词表扫 title+description+content，按 location 实体数与信号强度排序输出候选。词表覆盖多语种（英、德、法、西、葡、俄、土、意、罗、波、荷等）。
3. **原文页核验** — 对每个候选抓取原文页面，提取**正文全部内嵌图**（`<img>`、懒加载属性、`og:image`、`<source srcset>`），并过滤 logo/广告/推荐卡片——只看 API 主图会大量漏判。
4. **图像确证** — agent 亲自看图，三选一判定：
   - **类别 A — 严格遥感影像**：近正射（nadir）俯视、传感器影像质感、街区块级以上大范围地物；
   - **类别 B — 可定位地理影像**：倾斜航拍/高处俯拍/街景，画面含可识别地标、路牌、道路格局等定位线索。
5. **保存** — 命中报道的每一张合格图按原始分辨率保存，按发布日期分入 `遥感影像新闻/` 与 `地理影像新闻/` 两类目录，`article.md` 中写逐图来源清单。

## 关键设计

- **预算可感**：Starter 档 5000 请求/天；每次请求都记入预算账本，脚本输出 `requests_used_today` / `requests_remaining_today`。
- **页级进度账本**：每个已抓取的 (查询, 日期段, 页) 组合都会记录；中断后隔天续跑只补缺失页，零重复扣费。
- **追加去重缓存**：按 URL 去重追加，重跑不会为已缓存内容重复花钱。
- **降级手段**：额度告急时才启用主题关键词子查询或部分页扫描；实测踩过的 API 坑（裸日期陷阱、content 搜索失效、domain 参数被忽略、单页上限 20、`q` 超 100 字符报 400）全部写进 `SKILL.md`，由脚本规避或绕开。
- **不含任何密钥**：API key 从环境变量 `ALLNEWSAPI_API_KEY` 或本地密钥文件读取——不打印、不上传、不入库。

## 环境准备

依赖：Python 3.10+（仅标准库，无需第三方包）。

1. 获取 ALLNewsAPI key（分页/全文需要付费档）。
2. 用以下任一方式提供 key：
   - 设置环境变量 `ALLNEWSAPI_API_KEY`（推荐）；或
   - 把 key 放在工作目录下的 `allnewsapi_api_key.txt` 文件里。
3. **首次使用：探测 key 档位**——
   ```bash
   python scripts/probe_key_tier.py
   ```
   只花 2~3 次请求，把档位信息（单页条数上限、分页是否可用、全文是否可用）写入 `data/allnewsapi_limits.json`。抓取脚本会自动读取该文件：无分页权限的 key 直接拒绝 `--page > 1`（不扣请求），`--max` 超出档位上限时自动降档，不用靠烧请求去试错。更换 key 后重跑一次探测即可。
4. 可用环境变量调整文件位置：`ALLNEWSAPI_KEY_FILE`、`ALLNEWSAPI_BUDGET_LOG`、`ALLNEWSAPI_LIMITS_FILE`（或对应命令行参数）。

所有路径（缓存、输出、账本）均**相对当前工作目录**：

```
<工作目录>/
├── allnewsapi_api_key.txt      # 本地密钥文件（切勿提交到任何仓库）
├── data/
│   ├── allnewsapi_limits.json  # 探测到的 key 档位限制（来自 probe_key_tier.py）
│   ├── api_budget.jsonl        # 预算日志（必须保留，删了会破坏用量统计）
│   └── rs_cache/               # 按天全量缓存 + .ledger.json 页级账本
└── rs_news/
    └── <YYYY-MM-DD>/
        ├── 遥感影像新闻/        # 类别 A 命中（严格遥感影像）
        └── 地理影像新闻/        # 类别 B 命中（可定位地理影像）
```

## 使用

抓取某天全量扫的第 1 页：

```bash
python scripts/fetch_allnews_paid.py \
  --start 2026-11-01 --end 2026-11-01 \
  --query "" \
  --output data/rs_cache/2026-11-01_fullday.jsonl
```

然后用 `--page 2`、`--page 3`……继续翻页，直到 JSON 输出出现 `"nextPage": null`。筛查、核验、归档的完整流程见 [SKILL.md](SKILL.md)——那份文件才是技能本体，脚本只是抓取原语。

常用参数：`--max`（1–20，付费档上限 20）、`--category`、`--key-file`、`--budget-log`、`--timeout`、`--retries`。

## 安装为 agent 技能

把本目录复制进你的 agent 技能目录（如 `~/.claude/skills/remote-sensing-news/` 或所用 IDE 的对应位置），然后对 agent 说："用 remote-sensing-news 技能获取日期范围 X 的新闻，找出带遥感图/可定位照片的报道。" agent 会读取 `SKILL.md` 并执行整条流水线。

## 已知 API 限制（2026-11 实测，已固化进脚本与文档）

- Starter 档 5000 请求/天；单页超 20 条 → 403；裸日期只匹配当天零点 → 脚本自动扩展为完整 ISO 全天。
- content 全文关键词搜索在 API 端失效（仅 title/description 可匹配）；`domain` 过滤被静默忽略；`ai_entity_type` 必须与 `ai_entity_name` 成对，不可用。
- 深分页上限 500 页（单日查询约 1 万篇）。
- 普通新闻流中"配图为遥感/可定位影像"的占比约 **0.04%**——单日 0~5 条命中属正常波动，不要为此放宽判定标准。

## 仓库结构

```
SKILL.md                      # 面向 agent 的工作流程（技能本体）
scripts/fetch_allnews_paid.py # 逐次抓取脚本（含页级账本 + 预算日志）
scripts/probe_key_tier.py     # 首次使用档位探测（写入 data/allnewsapi_limits.json）
references/query-themes.md    # 应急降级用主题关键词子查询（每条 ≤100 字符）
```

## 安全提示

切勿提交 `allnewsapi_api_key.txt` 或任何含 key 的文件。脚本只把 key 作为 `apikey` 查询参数发给 `api.allnewsapi.com`，不会打印或写入日志。
