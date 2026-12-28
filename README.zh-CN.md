简体中文 | [English](README.md)

---

# MemPalace Evolve（记忆宫殿进化版）

**[下载最新版本](https://github.com/a2328275243/mempalace-evolve/releases/latest)**

![Windows 版桌面记忆库，使用示例数据](docs/windows-library.png)

Windows 10 / 11 x64 用户可以下载 `Setup.exe` 安装版，或完整解压 `Portable.zip`
后双击 `MemPalace.exe`。两个版本均内置 Python 和 MiniLM 模型，基础操作可以离线使用。

1. 点击 **新建记忆**，输入内容，选好分类和标签，点击 **保存记忆**。
2. 在顶部按关键词或语义搜索，在左侧按分类查看。点击星标将常用记忆加入 **我的收藏**。
3. 在 **备份与导入** 中导出或导入 JSON 文件。备份只包含当前分组内有效的记忆，不含知识图谱。
4. 在 **设置与帮助** 中打开数据目录、运行自检或复制 MCP 配置。使用其他客户端前请关闭桌面端。

从 v0.2.0 升级时请关闭旧程序并先备份数据。免安装版请解压到新目录。
若要继续使用旧版交互终端，请双击 `MemPalace-CLI.exe`。

安装版与免安装版默认共用 `%LOCALAPPDATA%\MemPalace Evolve\Data`。
卸载会保留记忆。请在关闭程序后备份该目录。更多说明见包内的 `QuickStart.txt`。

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

同一数据目录下的各个 wing 共享知识图谱和程序性记忆。
`errors` 和 `error_patterns` 房间默认存储程序性记忆。
需要严格隔离时，请为不同项目或用户分别设置 `MEMPALACE_PATH`。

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
