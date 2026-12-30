# 项目记忆与跨会话交接

v0.5.3 使用原来的本地向量库、中文模型和重排模型。桌面和接入的客户端可以在同一个数据目录中协作。升级前请先做完整备份，关闭旧版桌面、MCP 和 REST 服务，再启动新版。

## 从桌面开始

![项目管理，虚构示例](windows-projects.png)

1. 点击左上角项目名，创建或切换项目。桌面新建项目默认勾选严格隔离。既有项目保持原设置。
2. 切换只影响桌面。要让 AI 使用新项目，请在“AI 客户端”中预览并确认配置，随后重启该客户端。已经打开的其他客户端仍在原分组工作。
3. 进入“项目交接”填写目标、当前进度、已完成、下一步、约束与偏好、有效决定、待解决问题和最近验证。没有实际结果的内容不要填进“已完成”或“最近验证”。
4. 保存后可输入具体问题或“继续上次的项目”，预览会提供给 AI 的片段。预览不会累计检索或使用次数。存在冲突时进入“待确认”核对原文。
5. 在“全部记忆”里选中一条记录，打开“版本与反馈”查看来源、有效时间、旧版本和反馈。这里还可以移动记忆、设置共享和事实名。

![编写交接卡并预览上下文](windows-handoff.png)

## 一条决定改了几次

例如先规定归档周期为 20 天，改为 50 天，最后又回到 20 天。在同一项目和分类内，明确的短句变更可以建立替代关系。另一次写入最初的正文时，如果能唯一定位当前生效的后继记录，程序会将原文作为一次新的更正。用“版本与反馈”恢复旧版也会保留中间历史。需要恢复分类、标签或收藏时，使用“编辑历史”。

系统无法可靠解析所有自由文本。对已知记录，优先在桌面直接编辑，或者通过 `revise` 传入完整原文和 ID。旧稿、过期记录、越权记录和冲突列表的过期选择都会被拒绝。遇到这种情况请先读取新状态。

![版本与反馈，使用示例记录](windows-versions.png)

## 如何处理冲突

同一个分组、分类、事实名和适用范围构成一项可比较的事实。例如在“配置”里写入“数据库：SQLite”和“数据库：PostgreSQL”。两个值都没有充分依据时，详情会出现在“待确认”，自动上下文提示核对并移除这两个值。如果一个值获得明确确认，其他未确认值将被标为存在异议。只有通过确认操作选定生效版本，另一个版本才会在该流程中正式归入历史。

如果两条实际分别指测试与生产环境，在“版本与反馈”里为它们设置不同的适用条件，避免误合并。程序能认出部分简短的键值写法及常见设置句。对复杂关系请主动填写 `fact_key` 和 `fact_scope`。完整浏览仍可能看到历史或推测，关注结果中的状态和来源。

![比较记录并确定哪个版本生效](windows-review.png)

## 信任、使用和自动整理

| 信息 | 行为 |
|---|---|
| 用户输入与明确更正 | 桌面手工记录和手工更正带来源与确认时间。SDK 可明确传入 `verification="confirmed"` |
| 源码、配置、测试、文档 | 分别使用 `code`、`config`、`test_run`、`document`。保留来源线索，不自动断言仍然有效 |
| 自动摘要与推测 | 使用 `assistant_summary`、`assistant_inference`。未经确认的内容进入复核队列，不作为当前事实注入 |
| 已否定 | 从常规检索和交接排除。桌面保留正文供核对，可重新确认或删除 |
| 普通记录 | 未声明来源时默认 `note`。遇到证据不足或相似候选时，可能只作为带警示的线索提供 |

`retrieval_count` 记录本项目 SDK 及相应客户端召回返回的记录次数。`injection_count` 记录进入构造出的上下文的次数，不证明外部 AI 已实际阅读或采纳。两者都不等于有效反馈。只有显式的“有帮助”、确认、更正等操作会影响对应的反馈、状态和使用时间。查看 `useful_count`、`correction_count`、`rejection_count` 和 `last_verified_at` 时注意历史版本的有效期，更正后旧正文的有用反馈不会直接转给新正文。各项统计保存在本机。

## 项目隔离与备份

普通项目沿用共享图谱，相关排错经验可以跨项目复用。可将通用偏好放在“全局”项目，经确认后逐条选择“允许复用”。`recall` 只会跨普通项目选取有词面依据的可共享记录，`context_for` 和交接卡仍以当前项目为边界。移动时将一起转移关联版本并关闭共享。手工图谱关系独立管理。

严格隔离项目不接收其他分组的记忆，也不向其他分组提供记录，使用独立图谱。启用时不会把已有共享图谱复制到私有图谱。关闭隔离后仍保留原私有图谱，再次开启时可以继续使用。隔离属于应用级数据分组。能够读取整个数据目录、修改配置或恢复完整备份的人仍可能接触所有项目。不同信任主体请使用单独的数据目录和系统访问权限。

完整 ZIP 备份包括项目设置、交接卡、版本历史、反馈统计和私有图谱。恢复完整备份会替换全部分组，并保留恢复前的安全副本。单分组 JSON 用于迁移记忆，不能替代完整备份。独立撰写的交接卡、手工图谱事实、回收站与已有备份都需要单独管理。不要把敏感资料放入公共示例或发布包。

## 接入 SDK、MCP 与 REST

示例使用虚构项目，新会话仍需客户端获准调用本地工具。外部 AI 客户端不会被本程序自动读取，也无法保证每个客户端都会主动调用恢复工具。

```python
from mempalace_evolve import MemPalace

with MemPalace("./example-library", wing="report") as memory:
    memory.configure_project(strict=True)
    current = memory.resume_project()
    fields = dict(current["manual"])
    fields.update(goal="整理巡检报告", progress="校对表格", next_steps="复查第二批记录")
    result = memory.save_checkpoint(fields, expected_revision=current["revision"])
    assert result["updated"]
    key = memory.remember("周报模板采用双栏排版", room="preferences",
                          metadata={"fact_key": "排版", "source_type": "user"})
    info = memory.memory_info(key)
    memory.feedback(key, "confirm", expected_revision=info["revision"])

with MemPalace("./example-library", wing="report") as memory:
    print(memory.context_for("继续上次的项目"))
```

| Python 与 MCP 操作 | REST 路由 | 说明 |
|---|---|---|
| `resume_project` | GET `/resume_project` | 读取结构化交接。自动正文位于 `text`，按字符预算裁剪 |
| `save_checkpoint` | POST `/save_checkpoint` | 传完整 `fields` 和读到的 `expected_revision`。首次为空。冲突时重新读取并合并 |
| `preview_context` | POST `/preview_context` | 输入 `query`，显示候选依据或待确认项 |
| `review_queue` | GET `/review_queue` | 查看项目中的冲突、待确认和已否定记录 |
| `resolve_conflict` | POST `/resolve_conflict` | 用户确认后传 `conflict_id`、`selected_id` |
| `memory_info` | GET `/memory_info/{memory_id}` | 来源、状态、反馈次数和修订标记 |
| `feedback` | POST `/feedback` | 传 `memory_id`、`action` 和 `expected_revision`。操作为 `confirm`、`reject` 或 `useful` |
| `version_history` | GET `/version_history/{memory_id}` | 查看历次内容及有效区间 |
| `restore_version` | POST `/restore_version` | 传 `memory_id`、`version_id` 和版本链的 `expected_revision` |

Python 中相应 ID 参数名为 `drawer_id`。切换、创建、移动项目等管理操作由本地桌面完成。调用方声明的来源和确认状态属于应用数据，不能认证实际操作者。仅接入受信任的客户端。

### English quick reference

Call `resume_project` at session start, merge the latest `manual` fields and send the complete handoff with its revision to `save_checkpoint`. A failed compare-and-swap requires a fresh read. Use `review_queue` to inspect unresolved facts and `version_history` to inspect effective intervals before any rollback. Exposure counts are independent of explicit usefulness. Inferred memories stay pending until confirmation. Strict projects use their own graph and disable both directions of cross-project note sharing. Back up the entire directory through the desktop before upgrading.
