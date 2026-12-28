# 知序工作台 · 两个 Agent 的现场演示与源码讲解

**开场用一句话说清设计。** 用户在右侧把想法整理成调研草稿，点击「开始调研」后由主调研 Agent 生成可追溯的综述。右侧协作 Agent 随后读取这一版的进度、稿件和原文，帮助用户解释与核查。

现场先展示一条能回到 PDF 的引用，再讲这条引用如何产生。请听众留意谁撰写综述、谁完成了原论文中的实验，以及程序能核实什么。

## 一、演示顺序

### 上台前

- 从项目根目录双击 [启动工作台.cmd](../启动工作台.cmd)，用 [查看运行情况.cmd](../查看运行情况.cmd) 看状态。在「模型设置」核对各阶段的服务，测试连接。健康检查只能说明本地服务可访问，真实模型和文献源要分别验证。
- 准备一份有权展示的已完成项目，提前选定一段正文、一条引用和对应 PDF 的物理页。现场新任务受网络、来源和模型响应时间影响，可以在它运行时切换到已完成版本讲解，并说明屏幕所示版本。
- 有助于讲解的页面包括工作台、[源码讲解页生成器](../scripts/agent_walkthrough.py) 生成的本地页面和源码编辑器。避免投屏显示密钥、私人会话、完整模型请求或数据库。

以下时间为**演讲节奏建议**，实际运行耗时以「执行过程」为准。示例问题可按当前项目替换。

| 时段 | 操作 | 现场要证明的事 |
|---|---|---|
| 0 至 1 分钟 | 打开已完成的「调研报告」，点击正文的「证据 N」，在「证据索引」定位对应原文页 | 综述段落、原文摘录、论文文件能相互对应。对照原句，看有没有遗漏数据集、基线和适用条件。 |
| 1 至 3 分钟 | 「新建调研」，用下方示例先讨论、再改表单，观察题名、年份和篇数 | 普通讨论保持草稿，明确编辑会直接改字段。点击开始前还没有调研任务。 |
| 3 至 5 分钟 | 点击「开始调研」，打开「执行过程」，展开规划与检索、阅读与提取 | 说清工具调用、候选、全文、证据的区别。运行中可问右侧当前进度。 |
| 5 至 7 分钟 | 对照主图，定位 `stage_node`、`validate_stage` 和 `verify_fulltexts` | 说明前一步如何约束后一步，为什么有多次模型调用，暂停如何恢复。 |
| 7 至 10 分钟 | 在有成稿的版本先评阅报告，再用「问这篇论文」或「问这条证据」切到原始材料 | 右侧能区分当前综述、作者原文和用户建议。展开「参考依据」，核对题名、页码和摘录。 |
| 10 至 12 分钟 | 刷新同一版本、查看会话上下文，最后打开导出文件 | 解释版本隔离、对话压缩与稿件导出。以现场可复查的内容收尾。 |

### 现场可以逐句输入

1. **讨论**　“我想研究多模态智能体使用桌面软件时的评测。比较任务成功率和元素定位准确率这两个指标，只讨论，不改左侧。”
2. **拟题**　“围绕 OSWorld 的真实计算机任务与评估方法，拟一个适合本科综述的题目，直接填好题目和关注点。如果可联网，先查一下是否有公开资料。”
3. **精确编辑**　“保留题目，只查 arXiv，年份改为 2024 至 2025 年，最多 2 篇。缺少全文时自动换候选。” 核对范围、勾选状态和上限，再亲自点击「开始调研」。
4. **运行中**　“执行到哪一步了？请分开说明已取得的全文和已保存的证据。” 对照此刻的阶段快照。生成回复期间任务可能继续推进。
5. **回到调研报告**　“以这份综述的撰写者身份，介绍你写的研究问题、章节安排和一处需要收窄的结论。” 接着问“把刚才那处改成可直接替换的一段，保留适用条件。”
6. **固定原文**　选择一篇已读论文并点「问这篇论文」，输入“原作者怎样定义任务成功？说明依据在哪一页。材料不足时请指出缺口。” 如果示例论文没有这一指标，换成本篇实际给出的指标。
7. **固定证据**　点击「问这条证据」，输入“这句话能支持哪一个判断？把作者明确写出的内容和我们推断出的内容分开。” 返回整稿话题前清除固定范围。
8. **按显示编号追问**　清除固定范围，选择本版实际存在的两个编号，例如“对照证据 1 和证据 2，分别来自哪篇文献、哪一页？它们能否直接比较？” 将回答中的来源与「证据索引」逐条核对。

若只有三分钟，直接演示第 5、6、7 步，最后展示下文的三张图及同一条证据的回查路径。

## 二、两个角色为什么对应三张图

| 产品角色 | 触发时点 | LangGraph 入口 | 能改变的内容 |
|---|---|---|---|
| 右侧协作 Agent · 选题 | 项目处于草稿状态，用户发送消息 | [`build_topic_graph`](../src/litresearch/workbench/chat/topics.py) | 生成回答、候选及允许修改的字段。前端合并并保存草稿，用户可撤销尚未被后续编辑覆盖的变更。 |
| 主调研 Agent | 用户点击「开始调研」或恢复任务 | [`build_graph`](../src/litresearch/workbench/agent/graph.py) | 在当前任务内建立题录、全文、索引、证据、大纲、稿件和执行记录。 |
| 右侧协作 Agent · 研究对话 | 用户打开运行中或已保存的调研版本并提问 | [`build_chat_graph`](../src/litresearch/workbench/chat/graph.py) | 读取当前版本快照，保存消息、引用来源与对话记忆。可给出替换段落，不能直接覆盖已生成的正文。 |

**讲解口径。** 两个角色按用户任务划分。右侧在立项前后持有不同权限，因此用两张图分开处理。主图的五个节点是五个受约束的异步函数，可分别选择模型，也可共用同一个模型。程序决定何时调用工具、哪一步可写入、何时进入下一步。

```mermaid
flowchart LR
    A["右侧 · 选题图"] -->|"字段差异"| D["左侧草稿"]
    D -->|"用户点击开始"| T["任务版本 task_id"]
    T --> R["主调研图"]
    R -->|"逐步保存"| S[("SQLite 检查点及事件")]
    R --> F["PDF、索引和报告"]
    S -->|"当前版本快照"| C["右侧 · 研究对话图"]
    C --> M[("消息、引用和记忆")]
    M -->|"同版后续问题"| C
    D -->|"导入已保存的选题对话"| M
```

### 先讲清三个编号

- `session_id` 标识一个项目会话，项目可包含多个调研版本。`task_id` 标识其中一次调研。`message_id` 标识一条消息，流式回复订阅使用助手消息的编号。
- [`projects.py`](../src/litresearch/workbench/projects.py) 的 `open_empty` 在事务中优先复用未改动、未入回收站的空白草稿。改过内容或已开始调研后再点「新建调研」，会进入另一份空白草稿。
- 第一次从界面启动时，草稿编号用作任务编号，通常也等于会话编号。「追加调研」新建独立版本草稿，同一项目最多保留一份待启动的追加草稿。启动后，新的 `task_id` 仍归属原 `session_id`。项目有多个调研版本时，顶部才显示版本选择器。
- [`Store.create`](../src/litresearch/workbench/store.py) 核对 `draft_revision`、父项目和待接收回复，再将草稿转换为任务。`_import_discussion` 把立项问答及候选转入该版本消息。网页链接保存在选题上下文，正式论文证据由阅读节点重新取得。

## 三、右侧协作 Agent 的选题图

**先演示一条短路径。** 用户只改篇数时，系统只需识别意图并校验字段。拟题或比较候选时，再按需检索和组织建议。

```mermaid
flowchart TD
    A([START]) --> P["plan_query"]
    P -->|"chat / clarify / edit"| W["apply_changes"]
    P -->|"其他意图且有可用查询"| S["find_web"]
    P -->|"其他意图且无查询"| G["propose"]
    S --> G
    G --> W
    W --> Z([END])
```

| 节点 | 读入与产出 | 现场讲解重点 |
|---|---|---|
| `plan_query` | `TopicInput` → `SearchIntent`、`query`、`changes` | 识别本轮指令，同时读取当前表单、可选附件、近期对话和摘要。由 `next_step` 根据动作和可用检索词选择下一跳。 |
| `find_web` | 独立查询词 → `results` 或 `search_notice` | 联网开启且存在在线来源时，并发查询勾选的学术来源及可用的 DeepSeek 搜索。按题名、标识符和链接去重。 |
| `propose` | 当前草稿、用户意愿与检索结果 → `Advice` | 通常返回 2 至 3 个候选，包含题名、关注点、取舍与资料编号。`check_advice` 检查重复题名、无效序号和重复引用。 |
| `apply_changes` | 意图和建议 → 回答与草稿字段差异 | 推荐默认只读。用户明确采用候选或授权代填时，才按允许的字段合并题名、关注点和检索设置。 |

初始页与追加调研草稿都默认进入选题。[`topic_goal.py`](../src/litresearch/workbench/chat/topic_goal.py) 只根据用户本轮指令判断授权。明确要求闲聊时进入 `chat`。需要补充基本方向时用 `clarify`。只讨论时走 `discuss`。其余操作由 [`topics.py`](../src/litresearch/workbench/chat/topics.py) 的 `recommend`、`edit` 和 `configure` 分别负责拟题、明确修改与整体代填。

**可以演示一次三轮对话。** 第一轮描述研究对象和比较范围，展开候选的「相关资料」。第二轮补充“我关心推理显存，不准备训练模型”，观察研究方向变化，左侧保持原样。第三轮说“用第二个”，系统从已保存候选中原样取回题名与关注点，不重新生成，也不要求再次确认。用户主动点击「开始调研」后才创建主任务。

### 为什么能直接改表单，又不会随意覆盖用户输入

1. [`topic_form.py`](../src/litresearch/workbench/chat/topic_form.py) 用 `Changes` 限定可写字段。`resolve_changes` 核对候选序号、附件归属并去重，只返回实际变化。若用户说“采用第二个”，先取上轮第二个候选，再叠加本轮明确指定的字段。
2. 年份的编辑中间态可以为空。用户要求修改年份时，按合并后的起止年检查 `1900 ≤ 起始年 ≤ 截止年 ≤ 当前年`。普通聊天不会因未填完的年份或篇数被阻止。启动时 [`Request`](../src/litresearch/workbench/schemas.py) 再做完整校验。在线上限是 1 至 15 的整数，在线名额与勾选 PDF 合计最多 15 篇。年份和排除词作用于在线结果。
3. [`TopicPane.vue`](../frontend/src/TopicPane.vue) 先保存待发问题，再向 `POST /api/projects/{pid}/discussion` 发起请求。已发送问题与下一条输入分别保存在 `pendingQuestion`、`chatDraft`。`GET` 同一路径可接回进行中的流或待接收结果。
4. [`discussions.py`](../src/litresearch/workbench/discussions.py) 把本轮结果写入 `draft_replies`。[`App.vue`](../frontend/src/App.vue) 的 `patchDraft` 按字段版本合并，重连时还会比较发送快照。用户在等待中手改的内容优先。`PUT /api/projects/{pid}/draft` 保存新问答，服务端匹配本轮令牌后移除待接收记录。

可以打开 [选题检索实现](../src/litresearch/workbench/chat/topic_sources.py) 和 [`chat/web_search.py`](../src/litresearch/workbench/chat/web_search.py) 指给听众看，选题图通过 `search_provider` 检查搜索开关、官方服务地址和凭据。网页只帮助选题。主调研另有学术来源核验，研究对话图则查询本版已有材料。

## 四、主调研 Agent 的五个阶段

**现场指向「执行过程」。** 每行对应一个图节点。展开某一行可以看到更细的工具与模型活动。一次模型修订或一批备用查询都发生在当前节点内。

```mermaid
flowchart LR
    B([START]) --> S["search<br/>检索计划与候选"]
    S --> R["read<br/>全文和可定位证据"]
    R --> A["analyse<br/>复核与综合结论"]
    A --> O["outline<br/>章节和证据分配"]
    O --> W["write<br/>正文及审查"]
    W --> E([END])
```

### 1. 控制权如何转交给主图

[`App.vue`](../frontend/src/App.vue) 的 `start` 先检查表单并保存草稿，再提交 `POST /api/tasks`。[`api.py`](../src/litresearch/workbench/api.py) 检查附件、模型配置、草稿修订号与任务归属，写入任务后通过 `launch` 启动后台作业。HTTP 返回的是任务编号，论文稍后生成。

在 [`engine.py`](../src/litresearch/workbench/engine.py) 中，一次执行拥有自己的 `Engine`。`Engine.run` 用 `ainvoke` 调用已编译的图，注入当前任务的运行时上下文。编译结果可缓存，任务数据独立。

| 对照源码 | 作用 | 为什么分开 |
|---|---|---|
| [`GraphState`](../src/litresearch/workbench/agent/state.py) | 保存 `done`、计划、筛选结果、原文块、证据、大纲、章节、报告与用量 | 可序列化到 SQLite，供恢复、页面及研究对话读取。 |
| [`AgentContext`](../src/litresearch/workbench/agent/context.py) | 声明 `request`、`model`、`tools` 和 `check / emit / save`，由 `Engine` 提供 | 模型客户端、工具实例和停止信号仅在运行时存在。 |
| [`stage_node` 与 `validate_stage`](../src/litresearch/workbench/agent/graph.py) | 校验阶段顺序、运行处理函数、核对产物、追加完成标记并保存 | 统一处理所有阶段的进入与退出条件，避免仅凭模型回复就认定一阶段完成。 |

**现场读一遍执行顺序。** 以阅读节点为例，开始前 `done` 应为 `["search"]`。包装器记录阶段开始并等待 `read` 返回，检查停止信号，再检查已选论文、全文记录和证据。全部满足才追加 `read` 并写入“阶段完成”。下一个节点才会开始分析。恢复时会再次核对已完成阶段的产物，跳过其业务调用。`done` 必须是五阶段顺序的连续前缀，因此不能跳过阅读直接写作。

### 2. 每一步拿到什么，交付什么

| 阶段与入口 | 主要调用 | 产物与进入下一步的条件 |
|---|---|---|
| 01 [`search`](../src/litresearch/workbench/agent/nodes/search.py) | 模型产出 `Plan`，含查询词、备用词和子题。工具按来源查题录，合并上传资料、去重、排序。 | `plan` 已保存，有候选 `papers`，无待执行的 `next_queries`。备用论文放入 `reserve_papers`。 |
| 02 [`read`](../src/litresearch/workbench/agent/nodes/read.py) | 在线题录通过 `Relevance` 筛选后取全文，按页分块、索引。模型用 `Extraction` 提出引文和主张，程序回查原文。 | 每篇入选论文都有全文、文件摘要值、文本块和分析记录。至少有一条可定位证据。排除项单列于 `skipped_papers`。 |
| 03 [`analyse`](../src/litresearch/workbench/agent/nodes/analyse.py) | `audit_papers` 逐篇复核，`synthesize` 结合子题和复核材料生成 `Analysis`。 | 进入综合的证据都来自已复核论文。至少有一条带有效证据的结论。`gaps` 记录研究边界。 |
| 04 [`outline`](../src/litresearch/workbench/agent/nodes/outline.py) | 读取综合结论、证据，形成 `Outline.sections`。`validate_outline` 核对每个 `SectionPlan`。 | 至少有一个章节，每章有题目和非空的允许引用编号集合。后续正文引用只能取该集合内的编号。 |
| 05 [`write`](../src/litresearch/workbench/agent/nodes/write.py) | 按章组织材料，生成 `Section`，再用 `Review` 核对段落。正文完成后处理摘要、引言和结论，最后由 `render_report` 组稿。 | 正文与大纲逐节对应，段落非空且引用合法，报告已生成。图结束后 `Engine.run` 仍须复核全文、完成归档，任务才标为 `completed`。 |

### 3. 工具代码在哪里

[`agent/tools.py`](../src/litresearch/workbench/agent/tools.py) 是主调研工具入口。`ResearchTools.call` 为被包装的调用记录相同 `call_id` 下的开始和结束事件，附输入摘要、耗时、结果或错误类型。读上传元数据和归档复查是直接方法，不单独计作模型调用。

| 方法 | 实际实现与规则 |
|---|---|
| `uploads` | 读取已选上传编号对应的元数据。仅选择本地 PDF 时仍需模型完成分析与写作，跳过在线找文献。 |
| `search` | [`sources.py`](../src/litresearch/workbench/sources.py) 的 `ScholarSearch.search` 并发处理所选来源，包括 arXiv、OpenAlex、Semantic Scholar。`select` 过滤未知年份、越界和排除词，依据编号、规范化题名、DOI、arXiv 标识等合并重复记录。 |
| `discover` | 启用相应联网服务且选中 arXiv 时，可经 DeepSeek 发现 arXiv 链接，再用 `ScholarSearch.verify_ids` 回查学术题录。网页摘要仅供发现线索。 |
| `read` | [`reading.py`](../src/litresearch/workbench/reading.py) 的 `read_paper` 检查缓存或下载，`stream_pdf` 按块写临时文件，`read_verified_pdf` 检查 PDF、文本层和在线题录题名，`parse_pdf` 用 PyMuPDF 按物理页生成文本块。 |
| `index_blocks / related_blocks` | [`vectors.py`](../src/litresearch/workbench/vectors.py) 用 ChromaDB 按任务和向量配置隔离集合。默认采用 512 维词项哈希向量，配置 Embedding 服务后可使用语义向量。长文会在指定论文内检索相关块。 |
| `verify_fulltexts` | 比对文件 SHA-256、证据页码、文本块和原始引文。写作前与最终归档前均有检查。若已完成阅读的任务被恢复，也会先核对原件。 |

### 4. 速度、完整性和失败处理

- **候选数量。** 上限表示最多纳入多少篇。候选不够时，检索阶段按计划追加备用查询，`max_rounds` 默认 2、最多 3。阅读阶段遇到筛除或普通模式下载失败时，用候补补位。候补耗尽后，真实可用论文可能少于上限。
- **全文与送模范围。** 在线 PDF 单篇上限 100 MiB，手动上传单篇上限 30 MiB，解析最多 150 页。在线 PDF 前两页应与题录题名匹配。纯图片扫描件没有文字层时无法直接抽取。长文保存完整可提取文本，每篇用于抽取的原文块文本合计不超过 14,000 字符，优先保留开头、结果、结论、方法及相关块。`analysed_blocks` 可查实际选块。
- **证据复核。** 每篇按维度去重，每维至多 4 条，每篇至多 20 条，每批最多复核 8 条。模型输出达到上限并被截断时，满足条件的提取批次或复核批次会拆分。跨文献综合用 [`evidence_window`](../src/litresearch/workbench/agent/nodes/material.py) 按论文和维度选择完整记录，以约 48,000 个序列化字符为目标，优先保留已绑定的证据。
- **写作审查。** 单节初稿后最多修订两次。仍有个别段落不合格就剔除。若整节被驳回，仅从本节获准的已复核材料中选取可回查的直接摘录，标记 `model_reviewed=false`。没有可靠摘录则停止。首尾另做最多两轮审查，可合并各轮已通过的部分，缺失部分由 [`report.py`](../src/litresearch/workbench/agent/report.py) 基于现有分析与章节结构编排。
- **暂停与取消。** 严格全文模式或指定附件无法读取时保存进度并暂停。用户手动暂停会中止当前后台作业，继续时从最近检查点恢复。已保存的筛选、逐篇阅读、逐篇复核和章节可复用，尚未保存的调用可能重新执行。用户主动取消后，需通过「追加调研」开始新版本。
- **特别情况。** 所有下载候选都耗尽导致无法写作时，用户恢复任务可在阅读节点刷新来源地址。主图仍保持单向，分析、写作均无返回检索的边。老任务的事件历史可能含旧流程，应以实际版本记录为准。

## 五、右侧协作 Agent 的研究对话图

**做一次对照提问。** 在报告页问“你写的这篇综述主要比较了什么”，再固定一篇文献问“原作者做了什么实验”。第一问关注本系统撰写的稿件，第二问关注外部原论文。右侧通过版本编号、页面定位和问题内容共同决定本轮材料。

```mermaid
flowchart LR
    A([START]) --> P["prepare"]
    P --> F["find_material"]
    F -->|"默认模型对话"| R["respond"]
    F -->|"显式 lookup_only"| L["lookup"]
    R --> G["ground"]
    L --> G
    G --> E([END])
```

1. **加载当前版本。** [`ChatPane.vue`](../frontend/src/ChatPane.vue) 以 `POST /api/sessions/{session_id}/messages?stream=true` 提交问题、`task_id` 和定位。服务端验证任务与项目归属、定位对象，保存用户消息和等待回复的助手记录，返回消息编号。[`conversation.reply`](../src/litresearch/workbench/conversation.py) 重新加载任务快照、工具活动及同版本历史。
2. **`prepare` 确认对象。** [`readingContext.ts`](../frontend/src/readingContext.ts) 根据当前标签、滚动位置和点击对象生成定位。[`chat/context.py`](../src/litresearch/workbench/chat/context.py) 的 `resolve_scope` 从当前版本重建标题和位置。手动固定优先。自动跟随时，`discussion_target` 结合明确提问判断进度、整稿、章节、点名文献或跨文献比较。
3. **`find_material` 选择材料。** [`chat/retrieval.py`](../src/litresearch/workbench/chat/retrieval.py) 对本版证据和原文块做本地排序，结合指定对象、章节引用、页码、篇序、题名、关键词与近期引用。未固定对象的简单问候可走轻量路径。明确的进度查询使用状态与工具活动，省去整段论文材料。
4. **`respond` 或 `lookup` 生成答案。** 前者通过模型返回 `ChatAnswer`。后者由接口的 `lookup_only=true` 显式启用，只摘录匹配的本地材料。单篇概览请求遇到格式问题、尚无正文显示时，`paper_digest` 可返回该篇已复核的要点，要求有 PDF 文件摘要、页码一致、原句能在对应块中逐字找到。界面标为「原文要点」。
5. **`ground` 保存来源快照。** [`chat/graph.py`](../src/litresearch/workbench/chat/graph.py) 的 `respond` 把完整回答交给 `validate_answer`，核对本轮引用并识别明显的错误追问。`ground` 按编号取出本轮材料，组装题名、原文、页码和块号，交给 `Store.finish_chat` 保存，供「参考依据」回查。

**现场示例**　在文献库中点「问这篇论文」，输入“看看这篇论文”。`target` 指向这篇外部文献，`find_material` 只提供它的原句和证据，省去整份综述和无关的执行记录。清除固定对象后，输入“解释证据 21”，`numbered_evidence` 会在截取候选材料前按界面顺序定位。超出范围时不能借另一条证据代答。

### 右侧如何区分成稿与原论文

| 上下文字段 | 来源 | 可以回答 |
|---|---|---|
| `workspace / report_sections` | 当前版报告的二级标题和正文，尚未成稿时可使用已保存章节 | “这篇综述的结构是什么？这一节怎样改写？” |
| `papers / cited_in` | 按文献库顺序排列的外部研究。`manuscript_references` 根据正文和首尾绑定的证据回推引用章节 | “哪些章节引用了这篇文章？” 文献在库中不必然意味着正文已使用。 |
| `evidence / passages` | 已抽取证据与按需检索到的原文块 | “原作者报告了什么结果？原句在哪一页？” 原文块可能未进入正式报告。 |
| `progress` | 任务状态、阶段产物、检索记录、工具活动、模型用量 | “现在执行到哪里了？哪些候选没有纳入？” |
| `conversation_summary / history` | 同一调研版本的历史摘要与近期完整对话 | “按上轮的思路继续。” 用户偏好和旧回复不能替代文献依据。 |

常规提问的报告片段最多约 12,000 字符，另选至多 24 条证据和 8 个原文块，各有字符限制。整体评阅优先摘要、引言和结论，报告片段上限提升到约 18,000 字符，只取至多 12 条关联证据，避免大段原文挤掉评阅对象。选取依据和截断信息保存在上下文中，不能据此宣称每次回答都通读全部论文。

## 六、跨图共用的机制

### 提示词、数据结构和校验分别负责什么

以模型生成一句含论文事实的回答为例。[`chat/prompts.py`](../src/litresearch/workbench/chat/prompts.py) 要求区分原作者主张、综述推断和新建议。[`schemas.py`](../src/litresearch/workbench/schemas.py) 用 Pydantic 约束 `ChatAnswer` 字段和类型。图节点再核查 `evidence_ids` 是否属于本次提供的材料。若填了真实编号却误解了实验条件，仍需阅读原句和相关上下文。

主图各阶段的 [`prompts.py`](../src/litresearch/workbench/prompts.py) 和选题图自己的 `SYSTEM / PLAN` 也采用同样的分工。[`ModelClient.json`](../src/litresearch/workbench/model.py) 组织指令、结构定义、材料和上次校验反馈，解析模型响应，再调用节点传入的校验器。主图单次结构化调用在每个服务最多尝试 3 次。右侧每次模型调用至多尝试 2 次，含备用服务。该限制针对一次节点请求，选题、联网后组织建议和历史压缩分别计数。右侧两种对话使用 `chat` 配置，未单独配置时复用 `analyse` 对应的服务。切换模型只影响当前调用，不会改变主图阶段顺序。

### 三种流式连接如何区分

| 场景 | 传输内容 | 刷新后如何继续 |
|---|---|---|
| 主调研 | `GET /api/tasks/{task_id}/events` 使用 SSE 发送 `progress` 和 `done`，包括阶段、工具、用量、检查点事件 | 事件记录已在 SQLite 保存，可按游标或 `Last-Event-ID` 读取。工作台用历史事件补时间线，合并新阶段与检查点触发的快照刷新，丢弃旧版本和过时的响应。 |
| 草稿对话 | `POST /api/projects/{pid}/discussion` 返回流，末尾包含候选和字段变更等结构化结果 | `GET` 同一路径接回生成中的回复或读取尚待写入草稿的结果。 |
| 研究对话 | 先发消息，再用 `GET /api/sessions/{session_id}/messages/{message_id}/stream?task_id=…` 读取对应回复 | 已结束的流可返回 204，前端从同版会话快照恢复已存消息。 |

[`streaming.py`](../src/litresearch/workbench/streaming.py) 将 `phase` 用作等待状态，`delta` 只追加新文字，`done` 表示流结束。研究对话先读 `uses_paper_facts` 和 `evidence_ids`，`SourcePreview` 只在正文开始时检查一次来源声明，后续分片沿用检查结果。若模型先给正文，等整条回答通过检查再展示。单个编号、重复编号等格式差异在本机整理，不为此重新生成。

正文出现前才允许自动补救。已经显示的回答不会因下一帧出错而清空，也不会自动换模型重写。研究对话中断时保留片段，标记为未完成，不附正式引用、不进入后续摘要。选题页修改表单时等修改内容合法后才显示完成结果。前端 [`MarkdownReply.vue`](../frontend/src/MarkdownReply.vue) 解析 Markdown，并用 DOMPurify 和链接规则过滤显示内容。

**区分刷新、暂停和重启。** 刷新页面通常只中断浏览器订阅，后台作业仍能继续。暂停会停止当前调研作业。若服务进程重启，[`Store.reconcile`](../src/litresearch/workbench/store.py) 将未结束的调研标为 `interrupted`，未完成的研究对话标为失败，草稿已完成待接收的结果仍可接回。恢复依赖应用层 SQLite 检查点，当前部署面向单实例，未使用 LangGraph 原生持久化检查点。

### 上下文压缩会不会删掉对话

打开「会话上下文」可以查看摘要及已覆盖轮数。手动点击「压缩上下文」调用 `POST /api/context/{tid}/compress`，会使用模型。原消息保留。

- [`chat/memory.py`](../src/litresearch/workbench/chat/memory.py) 的 `completed_pairs` 只把同版且完成的相邻问答组成完整轮次，失败和取消回复不进入摘要。草稿通过 `draft_pairs` 整理为相同结构。
- 下轮生成前，未压缩对话超过 4 轮或累计达到约 11,000 字符时尝试自动压缩，保留最近两轮原话。手动压缩可覆盖全部完成轮次，后续对话仍尽量保留最近一轮原话以解析指代。
- `chat_summaries` 以版本编号保存 `summary` 和已覆盖轮数 `covered`。自动压缩失败时沿用已有摘要和近期原文。历史消息可回看，单次模型请求会控制实际携带的内容量。

## 七、用一条引用完成现场核验

选取正文中有明确实验条件的段落，念出一句可检验的主张。然后请听众指出应当核对哪个数字、任务或基线。

```text
sections[i].paragraphs[j].evidence_ids[k]
    → evidence 中 id 相同的记录
    → paper_id 对应文献库论文和 readings[paper_id]
    → block_id 对应 blocks 中的原文块
    → 证据 page 等于块的物理页码，quote 可在该块 text 中找到
    → 打开同一份 PDF，阅读原句前后文和实验条件
```

[`agent/evidence.py`](../src/litresearch/workbench/agent/evidence.py) 的 `original_quote` 先精确查找，必要时规范化空白、断行连字符及 Unicode 排版差异，并用偏移映射取回原文。无法定位的引文不进入证据集。原文块、证据编号和显示序号各有用途。

| 标识 | 含义 |
|---|---|
| `E-{paper_id}-{序号}` | 结构化证据内部编号，正文通过 `evidence_ids` 引用。 |
| `B-{paper_id}-{block_id}` | 对话引用的原文块标识，允许回答报告未展开但原文确有记录的问题。 |
| `[证据 N]` | [`publication_markdown`](../src/litresearch/workbench/manuscript.py) 根据本版证据列表顺序生成的展示编号。导出 JSON 中对应 `state.evidence[N-1]`。一篇论文可以有多条证据。 |

**现场追问“证据 35”时，为什么不会错拿第 35 篇论文？** 在没有手动固定材料的前提下，`numbered_evidence` 先按本版证据列表定位，`retrieve` 再控制本轮材料量。多个编号按提问顺序去重，超出范围的编号会标为缺失。由此可以定位常规检索上限 24 条之外的记录。举例来说，[编号映射测试](../tests/test_visible_evidence.py) 特意构造了两篇各有 20 条证据的文献，整稿第 35 条对应第二篇的第 15 条。这个数字来自测试样本，现场应以当前任务记录为准。

网页、Markdown、HTML、PDF 与 JSON 的 `state.report` 共用一份发布稿。ZIP 用于保存参考文献原件。正式论文、结构化证据和执行日志分开展示。文件名与页码可以帮助定位，最终仍应结合原文判断论断强度。

## 八、答辩时可能被追问什么

| 追问 | 建议回答 |
|---|---|
| 为什么用 LangGraph？ | 主调研依赖严格的前后条件，选题和追问则需要条件分支。三张图都显式定义输入状态、节点和边。图统一调度，程序可以对实际拓扑和阶段先后写测试。 |
| 两个 Agent 如何协同？ | 选题图提交经过校验的字段变化。用户启动时，草稿转换成版本化调研请求。主图逐步保存结果。研究对话按用户选中的版本读取状态，独立保存回答。三个过程通过任务编号和明确的数据结构衔接。 |
| 为什么五个阶段可能有几十次调用？ | 每篇文献要筛选、抽取、复核，正文按章写作和审查，模型还可能因格式或网络错误重试。看阶段进度、工具调用次数和模型请求次数时应分别计数。 |
| 向量检索和右侧追问的检索有什么区别？ | 阅读节点使用 ChromaDB 从长文选块。右侧研究对话在当前任务快照中按对象、页码、关键词和已有引用检索，不会每次重建索引或重新下载 PDF。 |
| 为什么能拿到全文却不能说逐字读完？ | 系统保留可打开原件和可提取的文本块。模型分析长文时只接收挑选出的部分块。可比较 `readings[paper_id].blocks` 与 `analysed_blocks`，说明实际覆盖。 |
| 如何证明没有虚构结论？ | 能验证题录和在线 PDF 题名匹配、文件一致、原句可定位、引用属于本章材料。模型另做语义审查。题录真实性、实验设计和概括是否严谨仍需人工复核，不能仅凭编号存在就断言结论正确。 |
| 能保证每次都一次生成论文吗？ | 对可用来源和正常模型响应，主图顺序执行，局部问题在当前步骤处理。缺少可靠全文或证据、材料损坏、模型持续失败都可能中止。此时保留已完成成果，不凭空补齐。 |
| 聊天里说“帮我改”会改哪里？ | 立项前可直接改草稿允许的字段。立项后右侧可给出替换稿，当前论文不会被聊天静默改写。改变调研条件并重新生成时用「追加调研」，保留旧版本。 |

## 九、讲解时如何核对源码

在项目根目录执行下面的命令。第一组只查看已编译图或使用已有任务生成讲解页，不发起新调研。讲解页含所选任务的片段，投屏前应确认可以展示。

```powershell
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
uv run --locked python scripts/agent_walkthrough.py --mermaid
uv run --locked python scripts/agent_walkthrough.py
Invoke-Item -LiteralPath .\outputs\agent-walkthrough\index.html
```

需要指定已完成版本时，给生成器追加 `--task` 和对应任务编号。讲解页载入的是历史任务成果与当前源码。用新版流程讲解时，优先选择新版生成的任务。若要现场展示三张图真实的节点和边，可直接从已编译图读取。

```powershell
@'
from litresearch.workbench.agent.graph import build_graph
from litresearch.workbench.chat.topics import build_topic_graph
from litresearch.workbench.chat.graph import build_chat_graph

for build in (build_topic_graph, build_graph, build_chat_graph):
    print(build.__name__)
    for edge in build().get_graph().edges:
        print(" ", edge.source, "-->" if not edge.conditional else "-?->", edge.target)
'@ | uv run --locked python -
```

最后选一项设计原则，对照自动化测试中的断言。下列测试包含模拟外部响应的用例，适合验证控制逻辑。真实搜索可用性和论文质量应另用现场材料检验。

| 想核对的设计 | 测试入口 |
|---|---|
| 自动填入、只讨论、来源与附件校验 | [test_topic_selection.py](../tests/test_topic_selection.py)、[test_topics.py](../tests/test_topics.py)、[test_ranges.py](../tests/test_ranges.py) |
| 主图顺序、缺失产物、任务隔离、断点恢复 | [test_agent_graph.py](../tests/test_agent_graph.py)、[test_fulltext_recovery.py](../tests/test_fulltext_recovery.py)、[test_task_controls.py](../tests/test_task_controls.py) |
| 稿件归属、固定范围、历史误判和来源回查 | [test_chat_agent.py](../tests/test_chat_agent.py)、[test_verified_sources.py](../tests/test_verified_sources.py) |
| 消息流、草稿重连、摘要压缩和版本隔离 | [test_streaming.py](../tests/test_streaming.py)、[test_discussion_memory.py](../tests/test_discussion_memory.py)、[test_sessions.py](../tests/test_sessions.py) |

更多逐函数说明可查阅 [主调研 Agent 源码讲解](agent-guide.md)，日常操作可查阅 [会话工作台使用说明](sessions-and-usage.md)。
