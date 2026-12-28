# 知序 · 智能文献调研工作台

面向综合工程设计课程的可运行第一版。依据最新选题报告，采用 **Python 3.12 + FastAPI + Vue 3 + LangGraph + SQLite + ChromaDB**，实现多源检索、渐进阅读、分层分析、证据约束写作与实时进度。

## 讲解 Agent 源码

现场演示可按 [两个 Agent 的讲解顺序与示例问题](docs/two-agents-demo.md) 操作。用 [全流程验证记录](docs/demo-validation.md) 对照每步产物、耗时和异常分支。

先读 [工作台 Agent 源码讲解](docs/agent-guide.md)，从 [LangGraph 图](src/litresearch/workbench/agent/graph.py) 进入 [五个节点](src/litresearch/workbench/agent/nodes)，在 [工具入口](src/litresearch/workbench/agent/tools.py) 查看每次调用如何记录。讲解页可逐个切换源码、产物和执行记录，也能从正文回查原文。

```powershell
uv run --locked python scripts/agent_walkthrough.py
Invoke-Item .\outputs\agent-walkthrough\index.html
```

讲解脚本从本机已完成的调研中只读提取数据，默认优先选择阶段事件完整的最新任务。用 `--task <ID>` 指定版本，用 `--mermaid` 单独输出图。首次使用请先完成一次调研。

## 启动

Windows 可直接双击 [启动工作台.cmd](启动工作台.cmd)，也可以在项目目录打开 PowerShell。两个入口使用同一份脚本。

```powershell
.\启动工作台.ps1
```

双击后保留标题为「知序工作台 · 8765」的主窗口。这里显示启动步骤、访问地址、调研进度和日志路径。脚本检查 Python 环境和前端锁文件，每次冷启动都重新构建页面，健康检查通过后打开默认浏览器。连续双击只启动一份服务。

**停止工作台**　在主窗口按 Q、Ctrl+C 或直接关窗。正常退出时正在执行的调研会暂停，下次打开项目后可从最近保存的进度继续。只关闭网页或日志查看窗口，服务会继续运行。更新代码前先停止工作台，再双击启动。

直接运行 PowerShell 脚本时，当前交互终端就是主窗口。从没有可见终端的环境启动时，脚本会自动打开独立窗口。

| 操作 | 命令 |
|---|---|
| 查看正在执行的调研、对话数量和最近日志 | `.\启动工作台.ps1 -Status` |
| 实时查看运行记录 | 双击 [查看运行情况.cmd](查看运行情况.cmd) 或运行 `.\启动工作台.ps1 -Follow`，关闭查看窗口不会停止服务 |
| 从 PowerShell 打开独立主窗口 | `.\启动工作台.ps1 -NewWindow` |
| 启动但不打开浏览器 | `.\启动工作台.ps1 -NoBrowser` |
| 重装前端依赖后启动 | `.\启动工作台.ps1 -Reinstall` |

手动启动可执行以下命令。

```powershell
uv sync --locked
cd frontend
npm ci
npm run build
cd ..
uv run litresearch-web
```

打开 http://127.0.0.1:8765 。服务只绑定本机；使用单 worker。运行目录下的 `data/` 保存配置、任务、论文与模型记录，请保留以恢复历史。首次安装需要网络。可用 `LITRESEARCH_PORT` 和 `LITRESEARCH_DATA` 设置端口与数据目录。

## 使用

浅色界面、执行链路和本轮课程主流程验收见 [验收记录](docs/course-flow-validation-2026-10-30.md)。在任务中打开「执行过程」，可展开工具输入输出、查看用时，并直接打开论文、证据和报告成果；同一会话的历史版本通过顶部下拉框切换。

1. 打开「模型设置」，选择协议，填写 API 地址和密钥。点「获取模型」后可筛选并选择，或手动填入模型 ID。测试连接后保存。在「模型分配」可为右侧对话与五个调研阶段分别指定主服务和备用服务。
2. 直接填主题，或在右侧「研究对话」说明研究方向。说“选第二个，近五年，最多 8 篇，只用 arXiv”即可更新草稿。「调研资料」支持选择在线来源、勾选 PDF 或混合调研。在线篇数手填，与勾选的 PDF 合计最多 15 篇。年份和数量在输入及启动时校验。点击「开始调研」才会创建任务。
3. 查看五阶段进度、文献库、阅读覆盖、证据索引与 token 用量。正文引用可点击回查原文。
4. 导出 Markdown、JSON、HTML 或 PDF。任务失败时先修复相应配置，再点击“恢复执行”。
5. 缺少模型或未取得可用论文时会显示原因。历史样例保存在本机，工作台仅开放正式任务。

## 右侧研究助手

[使用方法、独立对话图与验收记录](docs/sessions-and-usage.md) · [对话图源码](src/litresearch/workbench/chat/graph.py)

首页和追加调研默认围绕论文选题。[选题图](src/litresearch/workbench/chat/topics.py) 根据研究方向查找资料，再给出题目、关注点和取舍。补充偏好可以继续收窄，明确说“用第二个”或点击填入才更新草稿。要临时闲聊可以说“这轮先闲聊”。[选题资料工具](src/litresearch/workbench/chat/topic_sources.py) 并发查询勾选的学术来源和可用的 DeepSeek 搜索。调研开始后，研究对话自动识别左侧稿件、参考文献和证据。问“你写的这篇为什么引用它”可结合章节与原文追问。

## 已实现与边界

- 三个学术来源并发检索，按 DOI、标题和 arXiv 编号去重。配置 DeepSeek 搜索并勾选 arXiv 时，每轮联网查找论文并核验题录。
- 新调研只用可打开的全文 PDF。核对在线题名、提取页码、回查引文、校验文件一致性。文献支持逐篇预览和批量下载。
- 多子题合并分析、大纲证据映射、逐节写作、模型审查与最多两轮修改。
- 原文定位、未知引用拦截、论文方法与实验条件对比表。
- 项目草稿自动保存、空白复用、回收站、分版本会话、Markdown 流式回复及手动或自动压缩。操作详见[工作台使用说明](docs/sessions-and-usage.md)。
- SQLite 检查点、SSE 回放、刷新恢复、启动孤儿任务对账、暂停、继续和取消。
- Provider 配置脱敏返回；本地数据和密钥不进入 Git。

**质量边界：**默认向量为无需 API 的词项哈希检索，语义 Embedding 可另行配置。长论文只抽取有明确记录的选中块，不代表逐段完整阅读。PDF 解析不含 OCR、复杂表格/公式还原。原文匹配、模型审查通过也不能替代人工语义核验。实际验收情况见下方记录。

## 检查

```powershell
uv run pytest
uv run ruff check .
cd frontend
npm run typecheck
npm run build
```

默认测试不访问付费模型。`scripts/live_smoke.py` 是显式联网验收脚本，会使用本地模型配置和产生 API 用量；勿在已有工作台实例运行时用相同数据目录并行启动该脚本。

`uv run litresearch` 和 `uv run litresearch-web` 均启动同一工作台。

## 文档

- [第一版实现与边界](docs/v1-workbench.md)
- [第一版验收记录](docs/v1-validation.md)
- [API 配置清单](docs/api-setup.md)
- [课程评测方案](docs/evaluation.md)
- [历史 M0 验证记录](docs/validation.md)
- [参考项目说明](docs/references.md)

本项目独立实现核心代码；参考仓库用于设计研究。个人身份信息、学校原始报告、密钥、论文全文与本地运行记录不进入公开源码。
