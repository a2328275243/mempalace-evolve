简体中文 | [English](README.md)

---

# MemPalace Evolve（记忆宫殿进化版）

**[下载最新版本](https://github.com/a2328275243/mempalace-evolve/releases/latest)**

**[下载 Windows 10 / 11 x64 最新版](https://github.com/a2328275243/mempalace-evolve/releases/latest)** · [项目管理与接入指南](docs/project-memory.md) · [长期记忆评测](benchmarks/LONG_MEMORY.md)

## v0.5.3 让 AI 接着上次的工作继续

![项目交接与下次会话预览，使用虚构数据](docs/windows-handoff.png)

1. 点击左上角项目名，新建或切换项目。新建时可使用独立图谱，关闭跨项目记忆共享。
2. 在“项目交接”里保存目标、进度、决定、约束和下一步。右侧可以预览 AI 实际会收到的内容。
3. 在“待确认”里核对冲突和推测。选择“版本与反馈”可恢复旧决定、标记有用或否定记忆。
4. 通过“AI 客户端”核对项目配置，确认后重启客户端。新会话可调用 `resume_project`，或用 `context_for` 查询“继续上次的项目”。客户端需要启用并实际调用记忆工具。

完整版和 Lite 均内置 Python、MiniLM、中文 BGE 和 BM25，可离线使用。完整版多一个深度重排模型。本次没有增加新模型。请先备份并关闭旧客户端，免安装版请解压至新目录，双击 `MemPalace.exe`。

## 中文检索

![检索与版本入口，使用虚构数据](docs/windows-search.png)

| 想做什么 | 搜索方式 |
|---|---|
| 日常查找，包括型号和自然语言问题 | **智能混合**，默认使用语义与 BM25 双路召回，再按短语、型号和记忆状态排序 |
| 从一组相似内容中选出最相关的记录 | **深度重排**，完整版按分数差距动态复核最多 12 个候选 |
| 换个说法找回以前的记录 | **语义**，中文查询优先使用 BGE |
| 查错误码、版本号或零件型号 | **BM25**，按词频与区分度排名 |
| 直接匹配正文、分类或标签 | **精确**，按最近更新排列 |

升级后沿用原向量库。新版会区分原因、草案和已确认的决定。首次中文语义查询需要计算候选向量，大库可能需要等待几十秒。重启后会复用本地向量，可从“设置与帮助”清理缓存。
详情会显示命中来源及分数，分数仅用于排序，不表示正确概率。

[跨会话与检索评测](benchmarks/QUALITY.md) · [向量缓存与隐私](docs/vector-cache.md) · [中文模型](docs/chinese-model.md) · [混合检索](docs/bm25.md) · [深度重排](docs/reranker.md)

## 桌面使用

![Windows 版记忆中心，使用示例数据](docs/windows-dashboard.png)

1. 点击 **新建记忆**，输入内容，选好分类和标签，点击 **保存记忆**。
2. 在顶部按关键词或语义搜索，在左侧按分类查看。点击星标将常用记忆加入 **我的收藏**。
3. 将 TXT、Markdown、带文字层的 PDF、DOCX 或常见 DOC 文件拖入窗口，选好分类后确认导入。
4. 进入 **知识图谱**，搜索、连接和编辑实体。拖动节点、滚轮缩放，点击节点查看邻居及相关记忆。
5. 在 **记忆进化** 查看原因、勾选建议并确认执行，符合条件的操作可撤销。自动评分默认关闭。
6. 在记忆详情点击时钟查看旧版本。桌面删除进入 **回收站**，可恢复或彻底删除。
7. **备份与恢复** 提供完整 ZIP 和单分组 JSON。完整恢复会替换所有分组，恢复前自动保留原库备份。两种文件均未加密，请仅恢复可信备份。
8. 在 **AI 客户端** 中预览配置、确认接入并测试本机 MCP。桌面、MCP、REST 服务可同时连接。

![交互知识图谱示例](docs/windows-graph.png)

[进化、历史和回收站](docs/desktop-library.md) · [文档导入和客户端接入](docs/desktop-import-and-clients.md) · [共享服务与备份恢复](docs/local-service.md)

从旧版升级时请关闭旧程序并先备份数据。免安装版请解压到新目录。
若要继续使用旧版交互终端，请双击 `MemPalace-CLI.exe`。

安装版与免安装版默认共用 `%LOCALAPPDATA%\MemPalace Evolve\Data`。
卸载会保留记忆。直接使用 SDK 或旧版终端前请关闭操作同一数据目录的共享客户端。更多说明见包内的 `QuickStart.txt`。

> 面向 AI 工具的自我进化长期记忆系统

MemPalace Evolve 为 AI 助手提供了一个可以**存储事实、回忆上下文、促进有用记忆、衰减噪声记忆、解决冲突**的记忆层，并通过 Python SDK、REST API、LangChain 工具或 MCP 协议进行访问。

**核心理念：让 AI 助手跨会话记住项目，无需用户每次重复同样的背景信息。**

---

## 🎯 为什么需要 MemPalace？

大多数 AI 工具的记忆很弱。一次对话结束后，上下文消失，下一次会话从零开始。

MemPalace 专为长期工作场景设计：

- 📚 研究项目
- 💻 编码项目  
- ✍️ 写作项目
- 🧠 个人知识库
- 🤖 需要持久上下文的 AI Agent

它不是代码生成工具，而是**你可以接入现有 AI 客户端的记忆层**。

---

## ✨ 核心特性

- **🧠 持久记忆**：存储事实、决策、关系和项目上下文
- **🔍 语义检索**：检索与当前任务相关的记忆
- **🕸️ 知识图谱**：连接实体和关系，而非仅保存平面笔记
- **📈 记忆进化**：促进有用记忆，衰减弱记忆，减少重复
- **🔌 多适配器**：Python SDK、REST API、MCP 服务器、OpenAI 格式、LangChain 工具
- **🏗️ 项目分组**：使用 `wing` 名称区分各项目的常规记忆

---

## 🚀 快速开始

从源码安装需要 Python 3.10 或更高版本。

```bash
git clone https://github.com/a2328275243/mempalace-evolve.git
cd mempalace-evolve
pip install -e ".[mcp]"
```

运行健康检查：

```bash
mempalace doctor
```

使用 Python SDK：

```python
from mempalace_evolve import MemPalace

with MemPalace("./.mempalace", wing="demo") as memory:
    memory.remember(
        "该项目使用两阶段检索流水线。",
        room="architecture",
        metadata={"importance": 0.8},
    )
    for item in memory.recall("两阶段检索", room="architecture"):
        print(item["content"])
```

首次使用默认语义检索时，ChromaDB 会下载模型。离线试用可在启动前执行
`$env:MEMPALACE_EMBEDDING_BACKEND = "hash"`（PowerShell）或
`export MEMPALACE_EMBEDDING_BACKEND=hash`（Bash），按词和汉字匹配。
请为不同的向量模型使用不同的数据目录，避免混用两种向量。

---

## 🔌 与 MCP 客户端集成

安装 MCP 支持：

```bash
pip install -e ".[mcp]"
```

在任何支持 MCP 的客户端中添加 MemPalace 作为 MCP 服务器：

```json
{
  "mcpServers": {
    "mempalace": {
      "type": "stdio",
      "command": "python",
      "args": ["-m", "mempalace_evolve.adapters.mcp_server"],
      "env": {
        "PYTHONIOENCODING": "utf-8",
        "MEMPALACE_PATH": ".mempalace",
        "MEMPALACE_WING": "default"
      }
    }
  }
}
```

重启客户端后即可使用记忆存储、检索、进化、审计和查询工具。

- `MEMPALACE_PATH`：控制记忆数据库的存储位置
- `MEMPALACE_WING`：指定项目分组，例如每个项目一个 wing

普通分组可以共用图谱与相关排错经验。开启严格隔离后，项目使用自己的图谱，关闭双向跨项目共享。
`errors` 和 `error_patterns` 房间默认存储程序性记忆。
不同信任主体应使用各自的系统权限，并分别设置 `MEMPALACE_PATH`。

---

## 🔧 其他集成方式

**REST API：**
```bash
pip install -e ".[api]"
mempalace-server
```

**LangChain 工具：**
```bash
pip install -e ".[langchain]"
python examples/langchain_agent.py
```

**Cursor MCP 示例：**
```bash
python examples/cursor_mcp/verify_setup.py
```

**Claude Code Hook 示例：**
```bash
python examples/claude_code_hook/stop_hook.py
```

---

## 📁 项目结构

```
src/mempalace_evolve/    核心记忆系统、进化流水线、适配器、CLI 和 SDK
tests/                   回归测试
examples/                小型集成示例
docs/                    文档
pyproject.toml           包元数据和可选依赖
```

---

## 🛠️ 开发

```bash
pip install -e ".[dev,mcp]"
python -m pytest tests/ -v
python -m mempalace_evolve.cli doctor
```

---

## 🧭 当前方向

- 更好的自动摘要
- 更强的冲突检测
- 更完善的知识图谱提取
- 更清晰的记忆促进和衰减
- 能展示跨会话记忆改进的示例

---

## 📊 与同类方案对比

| 特性 | MemPalace | 传统 RAG | 向量数据库 | 云端知识图谱 |
|-----|-----------|----------|-----------|------------|
| 自我进化 | ✅ | ❌ | ❌ | ❌ |
| 本地优先 | ✅ | ✅ | ✅ | ❌ |
| 知识图谱 | ✅ | ❌ | ❌ | ✅ |
| 记忆促进 | ✅ | ❌ | ❌ | ❌ |
| 冲突检测 | ✅ | ❌ | ❌ | ❌ |
| 免费开源 | ✅ | 视情况 | 视情况 | ❌ |
| MCP 就绪 | ✅ | ❌ | ❌ | ❌ |

---

## 📄 许可

MIT。详见 `LICENSE`。
