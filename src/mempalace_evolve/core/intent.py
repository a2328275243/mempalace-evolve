"""Lightweight query/answer role alignment for Chinese notes.

Syntactic cues are soft evidence only. A decision question needs a resolution
or rationale; simply repeating a proposed action can otherwise dominate BM25.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WHY = re.compile(
    r"为什么|为何|为啥|原因|怎么(?:会|总|又|还|老|突然|一直|后来|就|才)|咋(?:会|又|还)|缘由|理由|出于|什么导致|怎么回事|问题出在|毛病|哪里出了|怎么.*[？?]"
)
_DECISION = re.compile(
    r"最终|最后|定下|敲定|决定|决策|选[用择了]|方案|定稿|采[纳用]|拍板|取舍|通过了|同意|批准|否决|改(?:为|成|用)|从.+换|放弃|改了|保留|取消|为什么[不没]|不再|不选|变更"
)
_HISTORY = re.compile(r"最初|以前|曾经|原本|原先|历史|旧版|上一个|之前|当初|起初|原来")
_NOW = re.compile(
    r"现在|最新|当前|现行|如今|目前|这次|新版|调整后|变更后|修改后|改版后|更新后|新(?:规|要求|计划|方案|标准)|生效|后来|最终|最后"
)
_WHEN = re.compile(
    r"几[点时日号月周天]|哪[天周日年]|何时|什么时候|多[久少长]|截止|时限|期限|频率|间隔|时间"
)
_COMMIT = re.compile(
    r"最终|最后|正式|获批|已(?:确认|通过|落实|签署|实施|生效|发布|采用|改|决定)|决定|确定|敲定|定稿|选定|选用|拍板|批准|采纳|否决|达成一致|结论|决议|转为|改为|改用|不再|仍用|继续使用|放弃|取消|替代|取代|决定不"
)
_REASON = re.compile(
    r"原因|理由|由于|因为|因此|所以|造成|导致|使得|以免|为了|考虑到|考虑了|顾虑|受限|鉴于|避免|为(?:了|降低|减少|防止|方便|提高|保证|满足|解决|防|节省)|因.+[，,]|以(?:减少|确保|提高|降低|防止|节省)|受.+影响|取决于|引发|归因|来自|源自|所致|根源"
)
_EXPLAIN = re.compile(
    r"发现|排查|定位|查明|分析|显示|反馈表明|复盘|观察到|记录(?:说明|指出)|验证|证实|测得|确认是|实测|结果表明|倾向于|[，,。]使|误[判触把用]|过[高低度大小强慢快]|不[足够稳便]|偏[低高差]|失败|异常|无法|缺少|不足|不兼容|不符合|发生|漏[掉失]|[被受].+[影响挡遮]|没有及时"
)
_TENTATIVE = re.compile(
    r"尚未(?:决定|通过|定案|实施|批准|确认|采用)|未(?:获批|采纳|通过|批准|定稿|实施|确认)|仅供|建议|拟定|待(?:定|审|批|讨论|确认)|备选|草案|提议|提案|暂拟|初稿|打算|计划|设想|候选|可选|预案|考虑过|仅(?:是|为)讨论|讨论稿|还在评估|还在讨论|仍在评估|如果|假设|是否应"
)
_OBSOLETE = re.compile(
    r"原先|原本|旧(?:版|规|方案|制度|流程|计划|通知|时间|标准|要求|安排|合同|系统|记录)|原定|上(?:一|个)版|先前|曾经|此前|最初|之前|以前|当时|过去|前一[个年季月]|已经?作废|已(?:取消|失效|更换|废止|过期|停用)|被(?:替换|取代|废弃)|不再(?:使用|生效|适用)|已被"
)
_EFFECTIVE = re.compile(
    r"现行|当前|现在|目前|自.+起|改为|调整[后为]|转为|更新为|修改为|更改为|新版|新(?:规|要求|计划|安排|季度|标准)|本(?:轮|期|季|周|月)|即日|生效|正式执行|执行中|已确认|开始执行|开始实施|按新"
)
_RESULT = re.compile(
    r"改为|改用|调整为|后改|最终采用|现在使用|现行|改成|变成|决定用|转为|替代原|目前执行"
)
_PUNCT = re.compile(r"[，,；;。！？!?：:\n]")


@dataclass(frozen=True)
class Intent:
    reason: bool
    decision: bool
    temporal: int


def classify(query: str) -> Intent:
    now = bool(_NOW.search(query))
    history = not now and bool(_HISTORY.search(query))
    temporal = -1 if history else 1 if now or _WHEN.search(query) else 0
    return Intent(bool(_WHY.search(query)), bool(_DECISION.search(query)), temporal)


def alignment(intent: Intent, text: str) -> tuple[float, float, float]:
    """Score a bounded passage. Do not use labels, project names, or document IDs."""
    if not (intent.reason or intent.decision or intent.temporal):
        return (0.0, 0.0, 0.0)
    text = text[:900]
    outcome = bool(_COMMIT.search(text))
    observed = bool(_EXPLAIN.search(text))
    cause = bool(_REASON.search(text))
    pending = bool(_TENTATIVE.search(text)) and not outcome
    old = bool(_OBSOLETE.search(text))
    active = bool(_EFFECTIVE.search(text))
    change = bool(_RESULT.search(text))
    multi = bool(_PUNCT.search(text.strip("，,。？！!? \n")))
    reason = decision = temporal = 0.0
    if intent.reason:
        reason = 0.10 * observed + 0.07 * cause + 0.04 * multi
        if outcome and multi:
            reason += 0.04
        if pending:
            reason -= 0.04
    if intent.decision:
        decision = 0.125 * outcome + 0.045 * change - 0.12 * pending
        if outcome and (observed or cause or multi):
            decision += 0.045
    if intent.temporal:
        if old and not change:
            temporal = -0.135 * intent.temporal
        elif active or change:
            temporal = 0.075 * intent.temporal
    if intent.reason and _DIAGNOSIS.search(text):
        reason += 0.09
    if intent.decision and not pending and _RESOLVED.search(text):
        decision += 0.05
    return reason, decision, temporal


# Small, generic polarity and paraphrase families. They match on both sides
# and have no effect when the question contains neither term.
_FACETS = (
    ("前端 前台 客户端 浏览器", "后端 后台 服务端 服务器端"),
    ("线上 生产环境 正式环境", "离线 测试环境 预发布环境 沙盒"),
    ("免费 无偿 免付费", "有偿 收费 付费"),
    ("上调 调高 加价 涨价 提高 增大 增长 变大 增加", "下调 调低 降价 降低 减小 下降 减少"),
    ("早上 清早 上午 早晨 清晨", "晚上 夜间 夜里 深夜 夜晚"),
    ("冬天 冬季 寒冬 入冬", "春天 春季 夏天 夏季 秋天 秋季"),
    ("左侧 左边 左手边", "右侧 右边 右手边"),
    ("楼上 顶层 顶楼 屋顶", "楼下 底层 一楼 地下室"),
    ("遮阳 阴凉 阴影 背阴 树荫 不晒", "日晒 暴晒 直射 强光"),
    ("安静 隔音 降噪 听不到 静音", "嘈杂 吵闹 噪音 很吵"),
    ("向外 外部 室外 户外", "内部 室内 屋内"),
    ("写入 存入 保存 存储 录入", "读取 读出 获取 加载"),
    ("失败 异常 故障 无法 报错 错误 不能", "顺利 成功 正常运行"),
    ("缩短 提前 加速 提速", "推迟 延期 延时 延迟 滞后 落后 慢半拍"),
    ("推送 发送 发出 转发 回传 发回", "收到 接收 收取 接到"),
    ("复用 重用 沿用 保留 不变 继续使用", "淘汰 撤销 废弃 取消 放弃 拆除 停用 去掉"),
    ("确认 批准 敲定 决定 通过审议 通过了 采纳", "否决 未批准 未通过 拒绝"),
    ("关闭 关掉 禁用 停止 暂停 停掉", "开启 开通 启用 打开 启动"),
    ("上行 上传 上报", "下行 下载 下发"),
    ("进口 输入 导入", "出口 输出 导出"),
    ("看不清 模糊 模糊不清 辨认 晕开 遮挡 视线 可见度", "听不清 听不到 耳鸣 声音 音频"),
    ("手动 人工 人为 手工 人工操作 值班员", "自动化 自动 无人值守"),
    ("隐私 匿名 脱敏 保密 机密 隐去", "公开 公示 发布 披露"),
    ("偏高 过高 太高", "偏低 过低 太低"),
    ("降本 节约 便宜 省钱 低价 少花 降低成本", "昂贵 更贵 高价 更高成本 成本较高"),
)
_GROUPS = tuple(tuple(re.compile("|".join(v.split())) for v in pair) for pair in _FACETS)
_REWORD = re.compile(
    r"怎么回事|为啥|缘故|怎么会|怎么总|咋回事|怎么老|为的什么|是怎么来的|毛病在哪|怎么突然|怎么一直|怎样会"
)
_RESOLVED = re.compile(r"决定|定下|通过|审批|同意|否决|选用|选择|放弃|落实|执行|批准|确认|拍板")
_DIAGNOSIS = re.compile(
    r"检查|排查|核查|定位|表明|分析|诊断|原因在于|证实|复盘|发现|测量结果|误判|误触|诱发|引起|造成|导致|从而|以致|使得|故障|异常|不足|未能|偏差|失真"
)


def facets(text):
    """Find unambiguous constraints, skipping groups where both sides are present."""
    matches = []
    for pair in _GROUPS:
        a, b = (regex.search(text) for regex in pair)
        if bool(a) != bool(b):
            matches.append(pair if a else pair[::-1])
    return matches


def facet_score(constraints, text):
    matched = conflicts = 0
    for same, other in constraints:
        hit, opposing = bool(same.search(text)), bool(other.search(text))
        if hit and not opposing:
            matched += 1
        elif opposing and not hit:
            conflicts += 1
    return min(0.115, matched * 0.085) - min(0.15, conflicts * 0.105)


def semantic_view(query):
    """Express a colloquial question as a request for an explanation or outcome."""
    info = classify(query)
    if not info.reason and not info.decision:
        return ""
    clean = _REWORD.sub("为什么", query).strip(" ?？。")
    if info.decision:
        return clean + "。最终的选择、决定与理由。"
    return clean + "。现象背后的原因和分析。"
