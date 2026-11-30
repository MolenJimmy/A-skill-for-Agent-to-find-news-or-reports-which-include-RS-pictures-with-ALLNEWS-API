# 主题查询词表（`--query` 用，URL 编码由脚本 urlencode 处理）

硬约束：
- **`q` 最长 100 字符**（实测 API 端 400 报错），每个子查询必须 ≤100 字符
- **content 全文搜索无效**（关键词只在 title/description 匹配）→ 词表必须宽泛，靠第一轮 agent 审查兜底

原则：
- 词表**偏宽**，靠第一轮文本筛查兜底（实测过窄的组合单日 0 命中）。
- 不支持通配符，词形变化用 OR 穷举（image / images / imagery）。
- 排除词统一加：`NOT (crossword OR Strands OR horoscope OR "word puzzle")`

每个子查询独立请求。日期范围每次最多 7 天，超范围分段。

## 主题 A — 卫星/遥感直连（拆两个子查询，召回优先）

```
satellite imagery OR "remote sensing" OR "aerial view" OR "drone photo"        (A1, 73字符)
"satellite image" OR "aerial imagery" OR "drone footage" OR "satellite photo"  (A2, 78字符)
```

## 主题 B — 灾害（配遥感图概率最高的领域，拆两个子查询）

```
(hurricane OR wildfire OR flood) AND (satellite OR aerial OR imagery)          (B1, 69字符)
(earthquake OR tsunami OR "oil spill" OR eruption) AND (satellite OR imagery)  (B2, 77字符)
```

## 主题 C — 军事/侦察

```
(military OR missile OR strike OR blockade) AND ("satellite image" OR imagery) (C, 77字符)
```

## 主题 D — 环境/测绘/农业

```
(deforestation OR glacier OR "ice shelf" OR reservoir) AND (satellite OR imagery) (D, 80字符)
```

## 主题 E — 航天任务与对地观测（可选）

```
(Planet Labs OR Maxar OR Sentinel OR Landsat) AND (image OR imagery OR photo)  (E, 76字符)
```

## 使用说明

- 优先级：A > B > C > D > E。预算紧张时按此顺序取舍。
- 每主题每天建议最多翻 3 页（60 条）即触发提前终止规则评估。
- 命中率长期偏低时可：扩大日期段、增补主题词（写入本文件并注明日期），不要放宽第一轮/第二轮判定标准。
