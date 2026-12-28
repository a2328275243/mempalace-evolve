# 导入本机文档和接入 AI 客户端

## 文档导入

在桌面端选择文件，或把多个文件拖入窗口。导入前请先确认文件中没有不希望 AI 客户端读取的内容。文件只在本机解析，导入后可用文件名或正文中的词查找。

| 文件 | 读取范围 |
| --- | --- |
| TXT、MD、Markdown | UTF-8、GB18030，以及带字节序标记的 UTF-16 和 UTF-32 文本 |
| PDF | 未加密、带文字层的正文，最多 500 页。纯扫描件需要先做 OCR |
| DOCX | 正文段落与表格文字，不打开嵌入对象或外部链接 |
| DOC | 常见 Word 97–2003 二进制文件的正文。遇到加密、旧版或特殊排版文件时请先另存为 DOCX |

一次最多 50 个文件，每个文件最多 32 MiB、100 万个正文字符。文档按自然句段切分为最多 900 字符的记忆片段，保留文件名、文件摘要与片段顺序。图库、页眉、页脚、批注、复杂排版等内容可能不完整，请保留原文件。

同一分组、同一分类中已有的相同片段会跳过。某个文件不可读时，其余文件仍会继续导入。若中途失败，可以重新导入。修改原文后再次导入只新增变化的片段，不会清除已有记忆。

## AI 客户端接入

1. 打开桌面端的 AI 客户端页面，选择目标客户端。检测依据是本机用户配置文件或目录。检测到配置目录不保证程序仍然安装。
2. 核对预览中的程序路径、数据目录和记忆分组。只连接受信任的客户端，连接后客户端可调用读写和删除记忆等工具。
3. 关闭目标客户端，确认配置后再重新启动该客户端。有些客户端还需要在自己的设置页启用或批准 MCP 工具。
4. 使用连接测试检查本机 MemPalace 的 MCP 握手与工具发现。该测试不在第三方客户端中登录或发送会话。最后请在目标客户端确认能看到记忆工具。
5. 如需停止使用，关闭目标客户端，选择断开并确认，然后重启客户端。断开只移除该客户端中的 MemPalace 条目，保留记忆数据。

| 客户端 | Windows 默认用户配置 | 配置格式 |
| --- | --- | --- |
| [Cursor](https://cursor.com/docs/context/mcp) | `%USERPROFILE%\.cursor\mcp.json` | JSON，`mcpServers.mempalace` |
| [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) | `%APPDATA%\Claude\claude_desktop_config.json` | JSON，`mcpServers.mempalace` |
| [Claude Code](https://code.claude.com/docs/en/mcp) | `%USERPROFILE%\.claude.json` | 用户级 JSON，`mcpServers.mempalace` |
| [Codex](https://developers.openai.com/codex/mcp/) | `%USERPROFILE%\.codex\config.toml` | TOML，`[mcp_servers.mempalace]` |
| [VS Code / Copilot](https://code.visualstudio.com/docs/copilot/reference/mcp-configuration) | `%USERPROFILE%\.copilot\mcp-config.json` | Copilot 本机全局 JSON，`mcpServers.mempalace` |

预览内容只包含本应用需要的配置。更改现有文件前会先在同一目录保存带 .bak 后缀的副本。原配置及备份可能含有其他服务凭据，请勿对外分享。若要恢复，关闭目标客户端并保留当前文件，再将对应备份复制到原配置位置。若路径改变，请重新配置。

若客户端使用其他设置目录或配置文件包含非标准 JSON 注释，请按界面预览手动合并需要的条目。不要用预览替换整份配置文件。
