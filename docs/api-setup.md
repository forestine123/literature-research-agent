# API 配置与尚需提供的服务

## 获取与测试模型

在「模型设置」填入接口协议、API 根地址、API Key。点「获取模型」后筛选并选择模型 ID。不提供列表的兼容服务可直接手填。点「测试连接」发起结构化请求，可能计费。只有点「保存设置」才写入本机数据库。列表中出现模型不保证它能生成文本或支持 JSON。

- `POST /api/settings/models/{provider_id}` 接受临时 Provider 配置，也可省略请求体使用已保存配置。后端访问 API 根地址下的 `/models`，仅返回去重后的模型 ID。协议示例见 [DeepSeek 模型列表](https://api-docs.deepseek.com/api/list-models/)。
- `POST /api/settings/test/{provider_id}` 测试当前草稿，不使用备用服务。修改地址或协议后需重新输入密钥。密钥掩码只能用于同名、相同地址和协议的服务。
- 「模型分配」中右侧对话默认跟随综合分析，单独分配时可另选备用服务。配置只影响后续调用，已保存的历史保持原样。

## 当前可用

用户提供的 DeepSeek Key 已仅写入本地 `data/workbench.sqlite3`，界面仅返回掩码，不进入源码和报告。

- Provider：DeepSeek
- 协议：`openai_compat`
- Base URL：`https://api.deepseek.com`
- 模型：`deepseek-flash`，通过真实 `/models` 查询确认可用
- DeepSeek 预设默认关闭思考模式（`disabled`）。可以在「生成参数」中重新开启。
- DeepSeek 预设每次最大输出 32,768 tokens，超时 180 秒。工作台可设置 256 至 65,536 tokens，实际输出取决于模型能力。工作台仅统计累计用量，服务商仍按实际请求计费。
- 五个 Agent 默认共用该 Provider，可在配置页分别调整或添加回退服务

已通过真实结构化连通性测试。真实任务的模型调用、输出和使用量见任务运行记录。官方协议参考：[DeepSeek JSON 输出](https://api-docs.deepseek.com/guides/json_mode/)。

## 按需联网选题

「模型设置 → 文献与向量 → 选题与文献联网搜索」可自动选择、指定官方服务或停用。自动选择优先使用对话配置中的 DeepSeek 官方服务，其次使用已有密钥的其他 DeepSeek 官方配置。第三方兼容服务的密钥不会用于官方搜索。

助手先用对话模型理解指令。修改参数和选用现成候选无需搜索。需要资料且服务可用时，调用 [DeepSeek 网页搜索](https://api-docs.deepseek.com/zh-cn/api/search/) 的 `POST /v1/tools/search`，向搜索端点发送提炼出的检索词。搜索和模型请求可能产生费用。来源链接去重后最多展示 6 条。

未配置搜索也可以讨论和编辑。搜索请求失败时会提示本轮未使用网页资料，对话仍可继续。正式调研勾选 arXiv 且联网搜索可用时，每轮同时使用学术来源和 DeepSeek 搜索，网页检索一次最多取 20 条线索。搜索端点只接收检索计划中的关键词，不上传 PDF 或聊天记录。仅提取 arXiv 官方链接的论文编号，通过 [arXiv API 的 id_list](https://info.arxiv.org/help/api/user-manual.html) 批量核验，再执行年份筛选、排除词过滤和去重。批量接口限流或不可用时，尝试从最多 6 个官方论文页核对题名、论文编号、年份、摘要和 PDF 地址。拒绝访问时停止对应请求。网页摘要不进入论文证据库。

## 检索服务

| 来源 | 当前本机实测 | 需要提供的内容 |
|---|---|---|
| arXiv | 无密钥查询成功，PDF 下载及解析成功 | 暂不需要 API Key |
| OpenAlex | 未提供 Key 的实测请求返回 HTTP 429 | OpenAlex API Key，填入工作台设置页 |
| Semantic Scholar | 未提供 Key 的实测请求返回 HTTP 429 | Semantic Scholar API Key，填入工作台设置页 |

限流不表示连接器代码未实现，也不证明有 Key 后一定可用；配置后仍需复测。系统按来源记录状态，可使用成功来源继续，绝不把接口故障写成“没有相关论文”。

官方入口：[OpenAlex 认证说明](https://help.openalex.org/api/authentication/)、[Semantic Scholar API](https://www.semanticscholar.org/product/api)。不要把密钥放在研究主题、提示词或论文文件中。

## 可选语义 Embedding

当前默认采用本地词项哈希向量，可运行 Chroma 索引与片段搜索，不需要额外 API。

若需更好的跨语言语义检索，另提供一个支持 OpenAI 兼容 `/embeddings` 的服务：

1. Base URL；
2. API Key；
3. Embedding 模型名。

在设置页添加对应 Provider，再在“检索 API 与语义 Embedding”中选择该 Provider 和模型。生成模型与 Embedding 模型是不同用途，不能仅把 DeepSeek 生成模型名填到 Embedding 字段。

## 可复现实测记录

模型服务配置可查看本机工作台；公开验收文档只记录服务名、模型名、调用数及 token，不公开凭据。配置切换会改变结果，真实质量结论只适用于对应模型、输入材料和运行参数。
