# 知序文献调研 Agent 源码讲解

[双 Agent 演示手册](two-agents-demo.md) · [实际验证记录](demo-validation.md)

**从报告第一段倒着讲。** 先让听众看到一条引用能回到哪篇论文的哪一段，再展示检索、阅读、分析、大纲、写作五个节点如何共同保住这条引用。贯穿整条链的约束是，每条正文主张都要绑定本章允许的证据，证据中的引文可以在对应的原文块中找到。

## 1. 先跑一遍

在 `literature-research-agent` 项目根目录运行。首次使用先执行 `uv sync --locked` 安装 Python 3.12 环境及锁定依赖。

```powershell
uv run --locked python scripts/agent_walkthrough.py
Invoke-Item .\outputs\agent-walkthrough\index.html
```

脚本只读本机已完成的调研，默认优先选择阶段事件完整的最新任务。用 `--task <任务 ID>` 指定版本，用 `--mermaid` 单独输出工作流图。首次使用请先在工作台完成一次调研。讲解页包含当前源码、所选版本的产物和执行记录，按左右键切换节点。分享前请检查材料的授权范围。

### 工作流之前的选题助手

[TopicPane.vue](../frontend/src/TopicPane.vue) 先保存表单与问题，再向 `POST /api/projects/{id}/discussion` 发送本轮请求。[discussions.py](../src/litresearch/workbench/discussions.py) 从已存记录还原上下文并管理后台回复。刷新后由同路径 GET 接回正在生成或尚未写入草稿的答案。兼容接口 `POST /api/topics/discuss` 仍可独立调用。[选题图](../src/litresearch/workbench/chat/topics.py) 和 [草稿校验](../src/litresearch/workbench/chat/topic_form.py) 共同决定本轮要做的事。

```mermaid
flowchart LR
    P["plan_query · 解析指令"] -->|自由对话、改参数或选现有题目| A["apply_changes · 返回变更"]
    P -->|需要资料且配置可用| S["find_web · 网页搜索"]
    S --> R["propose · 讨论或拟题"]
    P -->|无需搜索| R
    R --> A
    A --> F["左侧调研草稿"]
    F -->|开始调研| T["POST /api/tasks"]
```

- 草稿页默认协助选题。说出研究方向后，助手检索资料并给出 2 至 3 个题目。每个候选下面的「相关资料」可展开查看来源。偏好反馈会影响下一轮推荐。用户明确选题或授权代填后才修改左侧。
- [topic_goal.py](../src/litresearch/workbench/chat/topic_goal.py) 根据当前指令确定题名和参数的可写范围。清楚指定“用第二个”时，直接取最近保存的对应题名和关注点。明确要求闲聊时，`chat` 单独回复，不改草稿。
- `recommend` 拟题，`discuss` 讨论方向，`clarify` 在缺少研究方向时询问必要信息。`edit` 用于明确编辑或采用已给候选，`configure` 用于用户授权整体配置。
- [topic_sources.py](../src/litresearch/workbench/chat/topic_sources.py) 并发调用勾选的学术来源和已配置的 [DeepSeek 搜索](../src/litresearch/workbench/chat/web_search.py)。按可用年份、排除词及标识符去重。选题材料与正式调研的全文证据分开保存。
- [projects.py](../src/litresearch/workbench/projects.py) 在 SQLite 写事务中复用未改动的草稿，按修订号保存，删除项目时可从回收站恢复。开始调研用同一编号将草稿转成任务，保留消息时间、候选题和网页链接。追加调研沿用父项目，独立保存版本草稿与消息。
- [streaming.py](../src/litresearch/workbench/streaming.py) 将回答正文转为只追加的 SSE 事件。仅在正文显示前自动补救，研究对话若中途断开，会保留已接收部分并标注未完成。前端用 [MarkdownReply.vue](../frontend/src/MarkdownReply.vue) 渲染并过滤 HTML 和链接。
- [memory.py](../src/litresearch/workbench/chat/memory.py) 以版本为单位增量压缩前文，按需调用 `POST /api/context/{id}/compress`。摘要用于理解用户意图，不能作为证据。原始对话始终可查。

### 建议的 8 分钟顺序

| 时间 | 打开什么 | 讲解重点 |
|---|---|---|
| 第 1 分钟 | 讲解页 → 证据回查 | 从首段引用定位到具体论文、原文块和页码。 |
| 第 2 分钟 | 图与状态 → `build_graph`、`GraphState` | 介绍五个节点和每步的完成条件，指出状态与服务对象分别放在哪里。 |
| 第 3 至 4 分钟 | 规划与检索 → 阅读与提取 → 工具与模型 | 区分学术检索和指定 PDF，展示检索、解析、索引与片段查询。 |
| 第 5 分钟 | 阅读与提取 → `verified_findings` | 展示从原文到 `Evidence` 的校验。举一个模型返回错误块号的反例。 |
| 第 6 分钟 | 多文献分析 → 组织大纲 | 解释先逐篇复核、再跨论文综合的原因，说明章节允许引用哪些证据。 |
| 第 7 分钟 | 写作与审查 → `reviewed_section` | 依次查看初稿、审查意见和修订结果，再演示如何剔除无依据的结论。 |
| 第 8 分钟 | 图与状态 → `stage_node`、`Engine.run` | 展示如何跳过已完成的工作，说明自动化回归和实际调研的验证范围。 |

## 2. 从一个请求进入图

```mermaid
flowchart LR
    UI["Vue 3 工作台"] -->|"POST /api/tasks"| API["FastAPI · create / launch"]
    API -->|"创建、领取"| DB[("SQLite")]
    API -->|"后台任务"| E["Engine.run"]
    E -->|"ainvoke / context"| G["LangGraph 五个节点"]
    G -->|"结构化请求"| M["ModelClient"]
    G -->|"指定工具"| T["ResearchTools"]
    T --> P["学术来源、PDF、Chroma"]
    G -->|"save / emit"| DB
    DB -->|"事件回放 + 任务快照"| UI
    E --> R["report.md / report.json"]
```

1. [api.py](../src/litresearch/workbench/api.py) 中的 `create` 校验会话、上传文件和模型配置，`Store.create` 建立任务。`launch` 先用 `Store.claim` 条件更新取得执行权，再为这个任务创建停止信号和 `Engine`，通过 `asyncio.create_task` 后台执行。
2. [engine.py](../src/litresearch/workbench/engine.py) 从 SQLite 恢复请求、检查点及最新一条用量事件，装配模型和工具。`Engine.run` 调用 `build_graph().ainvoke(self.state, ..., context=self)`。同一进程缓存编译图，两个调研任务各自拥有运行上下文和状态。
3. [agent/graph.py](../src/litresearch/workbench/agent/graph.py) 中 `NODES` 明确关联节点名与函数，`stage_node` 对每个函数统一加上停止检查、完成跳过、阶段事件和检查点。业务函数更新本步工作副本，包装函数将结果作为图状态更新返回。当前图串行执行，副本只复制外层容器。若将来并行写同一字段，需要单独设计合并规则。
4. [store.py](../src/litresearch/workbench/store.py) 用同一事务保存任务快照和检查点事件。前端通过 `GET /api/tasks/{id}/events` 订阅 SSE，通过 `GET /api/tasks/{id}` 读取数据。[ExecutionTrace.vue](../frontend/src/ExecutionTrace.vue) 按 `call_id` 合并同一次工具调用的起止记录。
5. 写作完成后，`Engine.run` 检查阶段列表和报告，保存两份文件，再标记 `completed`。`GET /api/tasks/{id}/export/{format}` 支持 `md`、`json`、`html`、`pdf`。本地 `report.json` 保存结构化状态与对外显示的正文，接口导出的 JSON 还包括任务 ID、请求和状态。`sources` 输出按文献库原编号排列的全文 ZIP。

## 3. 读懂 LangGraph 拓扑

```mermaid
flowchart TD
    A([START]) --> S["search · 规划与检索"]
    S --> R["read · 阅读与提取"]
    R --> N["analyse · 多文献分析"]
    N --> O["outline · 组织大纲"]
    O --> W["write · 写作与审查"]
    W -->|"正文与报告完成"| Z([END])
```

工作台把五个阶段称为 SearchAgent、ReadAgent、AnalyseAgent、WritingOutlineAgent 和 WritingAgent。代码中它们是共享状态的五个异步函数。一个节点可能多次调用模型，也可能完全使用本地工具。不同来源在 `ScholarSearch.search` 内并发，五个图节点按边依次运行。

| LangGraph 机制 | 本项目的用法 |
|---|---|
| `StateGraph(GraphState, context_schema=AgentContext)` | [state.py](../src/litresearch/workbench/agent/state.py) 定义可保存的任务数据，[context.py](../src/litresearch/workbench/agent/context.py) 定义运行时可用的请求、模型、工具、停止检查和保存方法。服务对象与凭据不随图状态流转。 |
| `add_node` | 注册包裹后的业务函数。每个业务函数接收 `state, ctx`，可独立定位和测试。 |
| `add_edge` | 固定先后关系，例如 `read` 需要 `search` 提供候选论文。 |
| `stage_node` | 等待节点返回，由 `validate_stage` 检查产物，保存完成记录。恢复时核对已完成阶段的顺序与产物。 |
| `compile / ainvoke` | 编译一次，每任务异步执行。`recursion_limit = len(STAGES) + 2` 是图执行步数兜底。篇数、轮次和有限重试保证流程有界，模型累计用量只做统计。 |

### 状态如何变化

| 字段 | 由谁写入 | 谁读取、何时复用 |
|---|---|---|
| `done`、`round`、`next_queries` | 阶段包装器与检索节点 | `done` 只追加连续完成的阶段。检索批次和下一次查询单独保存。 |
| `plan`、`papers`、`diagnostics` | `search`、`read` | 计划在首轮保存，后续复用。来源状态与数量可在执行过程中追溯。 |
| `reserve_papers`、`skipped_papers` | `search`、`read` | 前者是本轮有上限的候选队列。后者记录已排除的论文、原因和去重键。两者均不提供写作证据。 |
| `screenings`、`readings[paper_id]`、`vector_mode`、`evidence` | `read` | 先保存筛选结果，再下载并保存原文块、分析范围和通过定位的证据。完成的论文可跳过。 |
| `audited_papers`、`analysis` | `analyse` | 复核会替换该论文的证据。已复核论文可跳过，跨文献综合会随材料变化重算。 |
| `outline`、`sections`、`frontmatter`、`report` | `outline`、`write` | 章节顺序由大纲决定。恢复时跳过已保存的正文，首尾通过审查后单独保存。 |
| `usage`、`warnings`、`reviewed_parts` | 模型计量与节点逻辑 | 用量跨恢复累计，警告与论文分开保存。首尾审查中已通过的部分可以复用。 |

## 4. 逐个节点讲业务规则

### 01　[search.py](../src/litresearch/workbench/agent/nodes/search.py) 规划与检索

**输入**为 `Request`。首次在线运行用 `Plan` 生成 1 至 3 条查询和子主题，先保存计划，再执行查询。候选不足时使用计划中的 `reserve_queries`，恢复时优先执行已保存的 `next_queries`。

| 任务 | 论文从哪里来 | 生成模型与补检索 |
|---|---|---|
| `include_online=false` | 勾选的 PDF 与文件名 | 用模型规划、提取和写作，固定材料范围 |
| `include_online=true` 且有 `uploads` | 勾选的 PDF 加在线候选 | 附件先保留，在线篇数和已选附件总计最多 15 篇 |
| `live` 且无上传 | arXiv、OpenAlex、Semantic Scholar 中所选的来源 | 模型生成检索计划，可按剩余名额补检索 |

指定 PDF 时按上传 ID 保留每一份文件。同名文件不会合并，在线篇数和排除词不会截断附件。在线检索时，[sources.py](../src/litresearch/workbench/sources.py) 的 `select` 先排除无年份、超出首尾年份或命中排除词的候选，用 DOI、规范化标题或去版本号的 arXiv ID 合并来源。主题、首条核心查询、最佳查询分别占相关性评分的 50%、30%、20%，标题命中权重是摘要的两倍。中英文交界处独立分词。补检索保留已读论文 ID 和原顺序。没有可用候选时任务失败，不能发布空报告。

跨论文综合时，[material.py](../src/litresearch/workbench/agent/nodes/material.py) 在证据序列化超过 48000 字符时，按论文和维度轮流选择完整证据。已绑定的引用优先保留。完整索引仍可在工作台查看。

### 02　[read.py](../src/litresearch/workbench/agent/nodes/read.py) 阅读与提取

1. `obtain_reading` 先根据在线题录和摘要判断相关性。主题不符记为 `excluded`，未通过 PDF 下载、标题或正文解析检查记为 `unavailable`。两类都不进入证据索引。默认从候补队列继续补位。每轮额外尝试至多 `min(2 × max_papers, 10)` 篇。启用 `fulltext_required` 或读取指定附件时，无法取得可用全文会保存进度并进入 `paused`，点击「继续」会重试。
2. `extract` 为原文块建索引。每篇送入抽取模型的正文最多 14,000 字符。优先保留前两块及结果、结论和方法相关段落，再按相关性补齐并恢复原文顺序。完整 PDF 保留供回查，`analysed_blocks` 记录实际覆盖。
3. 模型返回 `Extraction.findings`，包含 `dimension / claim / block_id / quote`。[evidence.py](../src/litresearch/workbench/agent/evidence.py) 的 `verified_findings` 在本批查找块，`original_quote` 先精确匹配，再用排版归一化和偏移映射还原原文。无法定位则排除。回答因输出上限反复中断时，`extract_batch` 只拆分当前批次。每篇完成后保存证据与阅读记录。所有论文都没有合格证据时停止。
4. `verify_fulltexts` 在写作和归档前核对本地 PDF 的 SHA-256 以及每条证据的页码、块号与引文。旧版摘要证据不能直接恢复写作，需追加调研。历史报告的阅读表根据当时的筛选记录显示原因，原件保持不变。

### 03　[analyse.py](../src/litresearch/workbench/agent/nodes/analyse.py) 多文献分析

`audit_papers` 对每篇按维度去重，每维最多 4 条、每篇最多 20 条。`audit_batch` 每次复核至多 8 条记录。当回答耗尽单次输出额度并且 JSON 不完整时，只拆分当前批次继续，直至单条。模型根据原文块返回 `EvidenceAudit`。`apply_corrections` 禁止未知和重复编号，并再次在原块中定位修正引文。落选或无法验证的条目不进入本轮综合。复核后没有可用证据会停止。

`synthesize` 将各子题、论文元数据与复核证据合并到一次综合分析中。`Analysis.claims` 至少包含一条带引用的结论。材料缺口保存在 `gaps` 中，兼容字段 `followup_queries` 不再触发检索。

### 04　[outline.py](../src/litresearch/workbench/agent/nodes/outline.py) 组织大纲

把 `analysis` 与证据交给模型，生成 `Outline.sections`。每个 `SectionPlan` 的标题应回答一个比较问题，并列出本章允许使用的 `evidence_ids`。提示词根据样本量建议最多 2 至 4 章，结构模型硬上限为 6 章。`validate_outline` 核对编号是否属于现有证据，错误可反馈给模型重试。这里先缩小可引用范围，写作时再核对段落是否越界。

### 05　[write.py](../src/litresearch/workbench/agent/nodes/write.py) 写作与审查

`corpus_context` 保存全局覆盖信息，`material` 只包含本节证据。这样模型能区分“该节未使用某篇论文”和“该篇没有任何证据”。`reviewed_section` 校验 `Section.paragraphs` 的引用，再要求 `Review` 判断事实支持。

- 初稿记作第 0 轮，最多两次修订，共最多三次章节审查。通过后按节保存。
- 最终仍有部分段落未通过时，剔除明确标出的段落并记录警告。全部被驳回时，只摘录分配给本章且已复核的原文，保留题名、页码、证据编号，并将 `model_reviewed` 标为 `false`。没有可核对的材料时停止。
- `render_report` 只编排研究内容、引文和参考文献。阅读进度、来源请求结果与模型核验记录独立保存在任务状态中，可从「文献库」和「执行过程」回查。对旧版任务，`display_report` 在读取时去掉系统附加的运行说明，保留原始存档和研究局限。
- [manuscript.py](../src/litresearch/workbench/manuscript.py) 把同一版存档转换为统一稿件。网页、Markdown、HTML、PDF 和 JSON 的 `state.report` 保留相同段落、五列表格、引用顺序与参考文献。完整引文存于 `state.evidence`，网页点击「证据 N」定位第 N 项。独立 HTML 和 PDF 中的引文在可匹配时跳转到对应参考文献。下载不再生成摘要或附录。
- `write_frontmatter` 根据已写正文和对应证据生成摘要、引言和结论，只提交实际引用的证据进行复核。审查意见用于下一轮修改，最多尝试两轮。两轮审查中合格的部分可合并，仍有缺失时，[report.py](../src/litresearch/workbench/agent/report.py) 用已有分析和章节结构补齐。模型请求本身报错仍按失败处理。

## 5. 节点需要哪些工具

[agent/tools.py](../src/litresearch/workbench/agent/tools.py) 提供统一入口。下表五个方法会产生 `tool` 事件。`ResearchTools.call` 执行前记 `running`，结束后记录同一 `call_id`、耗时和输出摘要或错误类型。`uploads()` 直接读取本地元数据，不计为学术检索。

| 调用点 | 工具及实现 | 输入 → 输出 | 何时发生 |
|---|---|---|---|
| `search` | `tools.search` → [ScholarSearch](../src/litresearch/workbench/sources.py) | 查询、来源、年份 → 候选 `Paper` 和来源诊断 | 启用了在线来源。同源串行，不同来源并发。arXiv 结果不足时可缩短查询再尝试。 |
| `search` | `tools.discover` → `ScholarSearch.discover` | 查询 → arXiv 编号 → 核验后的学术题录 | 选中 arXiv 且 DeepSeek 搜索可用时每轮主动查询。先用 API 核验，限流或故障时由 [arxiv.py](../src/litresearch/workbench/arxiv.py) 解析官方题录页。网页摘要不写入证据。 |
| `read` | `tools.read` → [read_paper / parse_pdf](../src/litresearch/workbench/reading.py) | 论文、失败是否暂停 → `Reading` 和按页文本 | 通过筛选或直接上传的论文。PyMuPDF 读取文本层，在线原文按块下载，单篇上限 100 MiB。手动上传单篇上限 30 MiB。两者最多 150 页，不含 OCR。 |
| `read` | `tools.index_blocks` → [VectorIndex.add](../src/litresearch/workbench/vectors.py) | 论文 ID、文本块 → Chroma 持久索引 | 有可读块时。键为论文 ID 和块 ID 的组合，重试时同键更新。 |
| `read` | `tools.related_blocks` → [VectorIndex.query](../src/litresearch/workbench/vectors.py) | 主题、关注点、论文 ID → 排序后的命中块 | 长文选块时按论文过滤。工作台“片段搜索”另走 API，可跨本任务论文检索。 |

**其他依赖**也要讲清各自的责任。

- [model.py](../src/litresearch/workbench/model.py) 中 `ModelClient.json` 在阶段主模型和可选回退模型之间切换，使用 OpenAI 或 Anthropic 兼容协议。每个服务至多尝试 3 次。模型请求次数与 token 用量按阶段汇总，累计值不会阻止任务继续。单次输出长度、超时与服务商限制仍生效。
- [prompts.py](../src/litresearch/workbench/prompts.py) 保存阶段约束和具体任务指令。`ModelClient` 组合系统指令、任务、结构定义、数据和上次校验反馈。[schemas.py](../src/litresearch/workbench/schemas.py) 用 Pydantic 检查字段和长度，程序再检查证据编号、原文及审查下标。`usage`、`retry`、`fallback`、`review` 与 `tool` 分开记录。
- 默认索引是 512 维词项哈希。可配置 OpenAI 兼容 Embedding 服务。模型名、主机、密钥在工作台「模型设置」设置，详见 [配置清单](api-setup.md)。
- [conversation.py](../src/litresearch/workbench/conversation.py) 为右侧助手独立启动 [对话图](../src/litresearch/workbench/chat/graph.py)。它读取当前版本的状态、近期消息、报告及已解析原文，按范围检索，选择模型回答或本地摘录，最后核对来源。只写入会话消息，不修改报告。讲解时可接着展示 [右侧对话图及实测边界](sessions-and-usage.md)。

### 从“你写的这篇”讲右侧对话图

1. [readingContext.ts](../frontend/src/readingContext.ts) 识别当前报告章节、正在浏览的文献和证据。[ChatPane.vue](../frontend/src/ChatPane.vue) 只提交对象类型、编号与自动跟随标志。手动固定与滚动跟随分开。
2. `prepare` 在 [context.py](../src/litresearch/workbench/chat/context.py) 校验当前任务并解析指代。报告页的“这篇”指本版调研稿，用户点选一篇原文后则优先解释那篇原文。报告章节来自保存的 Markdown 或已完成的草稿。`manuscript_references` 按证据编号反查外部论文被使用的章节，参考文献表和证据索引本身不计入正文引用。
3. `find_material` 在 [retrieval.py](../src/litresearch/workbench/chat/retrieval.py) 排序本地材料。整稿评阅优先摘要、引言、结论和已引用的证据。询问进度时直接读任务状态及工具事件，按调用编号取最终状态。问候走轻量分支。上轮已经评阅同一版稿件且本轮只确认对象时，`continuing_review` 会让模型接着上轮给出改稿。此分支检查与上轮的词项重合度，避免近似复读。
4. `respond` 与 `lookup` 二选一。前者通过 [model.py](../src/litresearch/workbench/model.py) 调用独立对话配置，默认沿用综合分析服务。后者只摘录本机材料。二者都走 `ground`，按本次提供的编号核对来源，保存页码、原文和定位快照。
5. 在界面演示时先问“看看这篇论文”，再定位具体证据追问“这里为什么这样写”。对照 [对话回归](../tests/test_chat_agent.py) 看跨版本拒绝、错误澄清重试和证据跳转。修改建议留在对话中，原报告保持不变。

## 6. 进入下一步前检查什么

| 阶段 | 完成条件 | 局部处理 |
|---|---|---|
| 检索 | 计划和候选已保存，没有待执行的查询 | 候选不足时才追加备用查询，默认最多 2 批，最多可设为 3 批。在线与上传合计最多 15 篇。 |
| 阅读 | 所有入选文献有可核验全文和分析记录，至少一条证据能回到原文 | 在当前阶段筛选和补位。所有在线全文均不可用时停止，用户恢复时可在阅读阶段刷新下载地址。 |
| 分析 | 进入综合的证据均完成逐篇复核，结论引用有效 | 记录材料缺口，限制结论范围。 |
| 大纲 | 至少一节，每章均已绑定可用证据 | 模型返回错误编号时，只重试大纲。 |
| 写作 | 章节与大纲逐一对应，段落引用均在本章范围内，报告已生成 | 只修改不合格的章节，归档前再复查 PDF 与引文位置。 |

`done` 必须与 `STAGES` 的连续前缀一致。用户暂停、取消或外部服务失败时，图不会提前启动下一节点。已开始的工具或模型调用可能重试，已保存的筛选结果、逐篇提取、逐篇复核和章节会复用。要改变研究范围，可通过「追加调研」创建新版本。

## 7. 如何证明引用和恢复真的有效

### 一条证据的往返路径

```text
sections[0].paragraphs[0].evidence_ids[0]
    → evidence 中 id 相同的条目
    → 取该条目的 paper_id 和 block_id
    → readings[paper_id].blocks 中 id 为 block_id 的块
    → 检查 quote 是否为该块 text 的连续子串
```

如果模型把 `block_id` 写成不存在的块，`verified_findings` 排除它。若正文引用了一条真实存在、但本章没获分配的证据，`validate_claims` 也会拒绝。若原文说“仅在小样本观察到提升”，正文写成“对所有数据有效”，即使原文位置和编号都正确，也仍需语义审查与人工判断。

### 暂停、继续与取消

`Store.checkpoint` 在 SQLite 保存应用层状态。重启后 `Store.reconcile` 把遗留的运行任务标为 `interrupted`。点击恢复后重新调用图，`stage_node` 依据 `done` 跳过整阶段，细粒度进度由 `readings`、`audited_papers`、`sections` 和 `frontmatter` 识别。模型计量通过 `Store.latest_usage` 从最后一条用量事件恢复。

运行时调用 `POST /api/tasks/{id}/pause`，工作台会中断正在等待的请求并保留最近一次检查点。调用 `POST /api/tasks/{id}/resume` 继续。例如第三篇抽取中断，前两篇有完整阅读记录便不重复抽取，第三篇未完成的调用可能重做。调用 `POST /api/tasks/{id}/cancel` 终止本次调研并保留已保存资料，取消后不能直接继续。已经发出的请求仍可能计费。当前按单实例、单 worker 使用，未配置 LangGraph 原生持久化 checkpointer。

### 现场可运行的验证

```powershell
# 核对编译图与工作台名称、恢复、长文选块、并行任务隔离、上传 PDF 与离线导出
uv run --locked pytest -q tests/test_agent_graph.py

# 单向流程、审查修订和大文件恢复
uv run --locked pytest -v tests/test_workbench.py -k forward_only
uv run --locked pytest -v tests/test_fulltext_recovery.py

# 全部离线回归与代码检查
uv run --locked pytest -q
uv run --locked ruff check .
```

[图回归测试](../tests/test_agent_graph.py) 使用临时目录。上传案例用生成的文本 PDF、真实解析器和模拟模型 HTTP 响应，故意先返回一个无效大纲编号，检查模型重试和用量。[流程测试](../tests/test_workbench.py) 注入模拟模型与模拟检索源，断言每个节点只启动一次，前一节点完成记录先于下一节点开始记录。[工具跟踪测试](../tests/test_tool_trace.py) 检查失败事件不会写出异常携带的密钥。

本轮验证范围见 [验收记录](v1-validation.md)。课堂演示可以说明控制流程、持久化和引用定位，真实多源召回率、模型事实准确性、语义向量效果仍需独立评测。
