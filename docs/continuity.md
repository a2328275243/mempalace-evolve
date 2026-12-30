# 跨会话记忆、纠错和删除

同一项目在不同会话中使用同一个数据目录和分组。升级前先备份并关闭旧版桌面、MCP 和 REST 客户端，再重新打开。已经接入 AI 工具后，客户端仍需获得工具权限并实际调用它们。应用不会自动读取所有客户端的聊天记录。

## 一条事实发生变化时

例如，团队最初约定每周三评审，后来确认改为周五。可以在桌面找到原记录并选择“编辑”。若不同小组各有一个评审日，请分别保存两条并写明小组。默认写入会保留文字不同的相似记录。相似内容仍然可能描述不同事实。

通过 AI 客户端纠错时，先调用 `recall` 取得原文和 `drawer_id`，对照用户的新决定，再调用 `revise`。如果只记得大意，先核对目标记录，避免误改同名项目。

```python
from mempalace_evolve import MemPalace

with MemPalace("./demo-library", wing="design") as memory:
    old = "设计评审定在每周三。"
    key = memory.remember(old, room="decisions")
    changed = memory.revise(key, "设计评审定在每周五。", expected_content=old)
    if not changed:
        print("原记录已变化或不可更新，请重新检索并核对。")

with MemPalace("./demo-library", wing="design") as memory:
    print(memory.context_for("现在设计评审是星期几？"))
```

| 接口 | 获取记忆 | 修改已核对的记忆 | 获取项目上下文 |
|---|---|---|---|
| Python SDK | `recall` | `revise(drawer_id, content, expected_content=...)` | `context_for(query, limit=10, max_tokens=2000)` |
| MCP | `recall` | `revise`，传入 `memory_id`、`expected_content`、`content` | `context_for` |
| REST | `POST /recall` | `POST /revise`，字段与 MCP 相同 | `POST /context_for` |

- `revise` 要求完整原文仍然一致，成功时保留 ID、分组、分类、收藏和标签。旧正文进入桌面版本历史。目标不可访问、已过期、已被替代、当前文本不符或与另一条记录重复时，返回 `false` 或 `updated=false`。不要用陈旧结果自动重试。
- 桌面保存也会校验打开编辑器时的版本。出现冲突时先复制草稿，刷新后再合并。不同应用应连接同一后台服务。多个独立进程直接写同一数据库不提供分布式事务保证。
- 普通 `remember` 写入保留不同事实。部分短句在同一项目和分类下出现明确更正或同一配置值变化时，旧记录会标为已被替代。启发式判断有误判和漏判风险。明确修改已有事实时优先使用 `revise`。
- 查看显式修改前的文本请打开版本历史。被自动标为历史的旧记录可通过“原先”“以前”等历史问题查找。当前问题不会自动恢复已删除或已经失效的旧结论。

## 怎样给 AI 提供上下文

`context_for` 默认只从当前分组取材，过滤过期项和不适用的历史项。没有足够匹配时可能返回空文本。问题与多条记忆只共享项目名称时，部分语义接近的片段会标为“相关线索，不能据此确认答案”，需要核对原文。它不验证事实真伪，也不会自动生成回答。字符预算沿用 `max_tokens` 参数名，按字符近似计算。

`recall` 用于浏览候选，范围更宽。原有的 `errors`、`error_patterns` 类别默认属于可复用经验。跨分组调用会检查查询与经验正文的关键词或完整标识是否对应，仍可能返回相关的其他分组经验。v0.5.3 的严格项目有独立图谱且不参与跨分组检索。不同信任主体仍应使用不同数据目录和系统权限。详见[项目与交接](project-memory.md)。

## 删除与隐私

桌面删除会移入回收站。从 SDK、MCP 调用 `forget` 永久删除时，同步移除该记录未归档的桌面版本和派生缓存，避免重新写入相同内容时继承旧历史。已经导出的备份、单独建立的图谱事实、回收站和其他客户端自己的副本需要分别管理。云端 AI 客户端可能收到你授权工具返回的片段，接入前请核对权限。

## English quick reference

Use one data directory and wing across sessions. Read the full original note with `recall`, then call `revise` with its ID, the corrected text and the original `expected_content`. If the update fails, fetch the latest text before deciding whether to retry. Successful corrections retain the ID and prior desktop version. `context_for` limits automatic context to the current wing and may return no text or a marked lead. Check uncertain evidence before using it. Use separate directories for strict project isolation.
