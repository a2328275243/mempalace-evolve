"""Evidence checks shared by search and prompt context, using only the scoped notes."""

from __future__ import annotations

import re
from dataclasses import dataclass

_OLD_QUERY = re.compile(
    r"以前|原先|原来|上一版|上一?个版本|旧版|历史|最初|一开始|起初|当初|曾经|旧的|之前的|改动前|过去的"
    r"|\b(?:original(?:ly)?|old|previous(?:ly)?|formerly|historical)\b",
    re.I,
)
_CURRENT_QUERY = re.compile(
    r"现在|目前|如今|当前|最新|现行|最终|最后|新(?:版|规|计划|方案|安排)|(?:调整|变更|修改|更新|改版)后"
    r"|\b(?:current(?:ly)?|now|latest|newest)\b",
    re.I,
)
_OBSOLETE = re.compile(
    r"旧(?:版|表|规|通知|计划|课表|系统|流程|合同)|原定|原先|原本|起初|最早|最初|一开始|此前|曾经|"
    r"上一版|上季度|上个季度|仅(?:供)?存档|已(?:撤回|被替代|被取代|被替换|失效|作废|废止|过期|取消)|不再(?:适用|有效|执行|沿用)"
)
_ACTIVE = re.compile(
    r"已(?:经)?生效|启用|定稿|批准执行|正式(?:采用|发布|确认|决定)|现行|当前|新版|新(?:规|课表|标准)|本(?:周|月|季|学期)|"
    r"自.{1,10}起|调整(?:后|为)|改(?:为|成|到|用)|更新(?:后|为)"
)
_DRAFT = re.compile(
    r"尚未(?:批准|决定|确认|定案|通过)|未(?:获批|通过|定稿|采用|采纳|实施)|草案|提议|预案|初稿|拟定|"
    r"拟(?:用|将|采用|改为)|备选|待(?:定|审|批|讨论|确认)|还在讨论|征求意见稿|(?:方案|申请|建议|提案).{0,7}(?:撤回|驳回|退回|否决)"
)
_ASK_DRAFT = re.compile(
    r"提议|预案|草案|计划过|备选|当时|被否|没(?:选|用)|不(?:采用|选|用)|未通过|否决|撤回|驳回"
)
_REFERRAL = re.compile(
    r"另(?:行(?:通知|规定|登记|处理|安排)|有(?:规定|安排|通知)|见|一份)|以[^。；，,]{1,14}为准|"
    r"不(?:在此|属此|予受理|适用|等于|包括|包含|涉及|代表|负责|受理|归)|不能作为|不提供|不属于|未(?:说明|提供|记录)|"
    r"仅(?:供|限|适用于|针对)|只(?:针对|限于|适用于|覆盖|留给|负责|管)"
)
_EXCLUDED = re.compile(
    r"另(?:行|有规定|有安排|一份)|以[^。；，,]{1,14}为准|不(?:等于|代表|适用|予受理|属于|受理|提供|负责|归)|"
    r"不能(?:作为|用来|代替)|不是[^。；，,]{1,15}(?:通知|规定|依据|时间|地点)|"
    r"(?:仅|只)(?:针对|适用于|覆盖|留给)|已(?:经)?(?:撤回|否决|废止|作废)|"
    r"(?:驳回|退回)了?(?:此|该|这项)?申请|未(?:获批|通过|采纳|采用)"
)
_CLOSED = re.compile(r"是否|能否|可否|是不是|有没有|行不行|[吗么][？?。]?$")
_MOTION = re.compile(r"讨论|提案|提议|草案|拟定|备选|建议|申请|方案")
_VERDICT_QUERY = re.compile(
    r"是否|通过|采纳|获批|结果|如何|怎么样|怎么处理|否掉|未采用|被拒|被否|驳回|否决"
)
_VERDICT = re.compile(
    r"未获通过|未通过|未采纳|被(?:否决|驳回|退回)|已(?:经)?(?:否决|批准|获批|通过|采纳)|决定(?:采纳|不采纳|拒绝)"
)
_LIMIT = re.compile(r"(?:只|仅)(?:针对|适用于|覆盖|留给|限于|负责)")
_CLAUSE = re.compile(r"[，,。；;！!]\s*")
_QUESTION = re.compile(
    r"哪|什么|为啥|为何|谁|何时|如何|多少|几[时点天次月年秒号]|多久|怎么|怎样|是否|吗|[？?]"
)
_ANY_NUMBER = r"(?:\d+(?:\.\d+)?|[半零一二两三四五六七八九十几百千万]+)"
_FORMS = tuple(
    (re.compile(q, re.I), re.compile(a, re.I))
    for q, a in (
        (
            r"多少钱|价格是|收多少(?:钱|元)|费用多少",
            _ANY_NUMBER + r"\s*(?:元|块|美元|英镑|欧元)|人民币|免费|无偿|不收|免收|￥|¥|[$€£]",
        ),
        (
            r"几秒|多少秒|几分钟|多少分钟|多长时间|多久|几小时|几天|多少天",
            _ANY_NUMBER
            + r"\s*(?:毫秒|秒|分钟|小时|天|日|周|个?月|年|刻钟|ms\b|min\b|h\b|s\b)|永久|立即|不限时|随时|实时|半小时|每[日周月年]",
        ),
        (r"几点|哪个时刻", _ANY_NUMBER + r"\s*(?:点|时|[:：]\d)"),
        (
            r"星期几|礼拜几|周几|哪天|哪一天|几号",
            r"(?:周|星期|礼拜)[一二三四五六日天末]|[年月]\s*\d+|周末|[0-9一二三四五六七八九十]+[号日]",
        ),
        (
            r"什么型号|型号(?:是|叫|[？?]|$)|哪(?:台|一台|款)|什么规格",
            r"[a-z]+[-_./ ]*\d|\d[-_./ ]*[a-z]+|\d{3,}",
        ),
        (r"采样率|多少赫兹|多少\s*[kmg]?hz", r"赫兹|[kmg]?hz|每秒"),
        (r"几位小数|小数点后几位", r"小数|精确到|取整|整数"),
        (r"多重|重量是多少|多少(?:公斤|千克|克)|最大体重", r"公斤|千克|克|斤|吨|\d\s*[km]?g\b"),
        (r"多少\s*(?:gb|mb|tb)\b", r"\d\s*[mgt]i?b\b"),
        (
            r"容量(?:是|有|为)?多少|多大容量|容量多大",
            _ANY_NUMBER + r"\s*(?:[mgt]i?b|[mk]?a[h时]|毫安时|安时|升|毫升|字节)",
        ),
        (
            r"多少度|多少摄氏度|温度(?:是|为|有)?多少",
            _ANY_NUMBER + r"\s*(?:度|℃|℉|°|摄氏度|华氏度)",
        ),
        (
            r"多少(?:千米|公里|米|厘米|毫米)|距离多远",
            _ANY_NUMBER + r"\s*(?:千米|公里|米|厘米|毫米|[kcm]?m\b)",
        ),
        (
            r"多少(?:毫伏|伏|安培|毫安|瓦)|电(?:压|流)(?:为|是)?多少",
            _ANY_NUMBER + r"\s*(?:伏|瓦|安培|安|毫安|[mk]?[vaw]\b)",
        ),
    )
)


def historical(query: str) -> bool:
    """Explicit requests for the current rule override a reference to its history."""
    return bool(_OLD_QUERY.search(query)) and not _CURRENT_QUERY.search(query)


@dataclass(frozen=True)
class Question:
    past: bool
    current: bool
    direct: bool
    proposals: bool
    verdict: bool
    closed: bool
    form: re.Pattern | None
    text: str


def question(query: str) -> Question:
    return Question(
        historical(query),
        bool(_CURRENT_QUERY.search(query)),
        bool(_QUESTION.search(query)),
        bool(_ASK_DRAFT.search(query)),
        bool(_MOTION.search(query) and _VERDICT_QUERY.search(query)),
        bool(_CLOSED.search(query)) and not re.search(r"什么|怎么|为什么|为何", query),
        next((answer for prompt, answer in _FORMS if prompt.search(query)), None),
        query,
    )


def assess(q: Question, text: str) -> tuple[float, float]:
    """Return soft evidence scores. Never remove a candidate from search."""
    if not (q.past or q.current or q.direct or q.form):
        return 0.0, 0.0
    form = 0.0
    if q.form:
        form = 0.10 if q.form.search(text[:900]) else -0.13
    # Whole-note scope cues are unsafe on long, multi-topic documents.
    if len(text) > 110:
        return 0.0, form
    scope = 0.0
    old = bool(_OBSOLETE.search(text))
    active = bool(_ACTIVE.search(text))
    if q.past:
        if old and not active:
            scope = 0.16
    elif q.current:
        if old and not active:
            scope = -0.20
        elif active and not old:
            scope = 0.09
    if q.verdict and _VERDICT.search(text):
        return 0.20, form
    if q.direct and not q.past and not q.proposals and not q.closed:
        if _DRAFT.search(text) and not active:
            scope = min(scope, -0.24)
        # A note can answer the question in its first clause and give a
        # separate rule for other people or conditions in a later clause.
        clauses = _CLAUSE.split(text)
        scoped = []
        for i, clause in enumerate(clauses):
            limit = _LIMIT.search(clause)
            if limit and i:
                target = clause[limit.end() :]
                if not any(target[j : j + 2] in q.text for j in range(len(target) - 1)):
                    continue
            scoped.append(clause)
        evidence = "。".join(scoped)
        if _REFERRAL.search(evidence):
            scope = min(scope, -0.17)
        if _EXCLUDED.search(evidence) and not active:
            scope = min(scope, -0.40)
    return scope, form


def context_reason(features: dict, model: str, past: bool) -> str:
    """Keep browsing permissive. Prompt context needs stronger evidence."""
    if not features:
        return "no_evidence"
    if not past and features.get("status_adjustment", 0) < 0:
        return "inactive"
    if features.get("phrase"):
        return "matched"
    if features.get("has_identifier") and features.get("identifier_match", 0) < 1:
        return "identifier_mismatch"
    if features.get("answer_form", 0) < 0 or features.get("scope", 0) < 0:
        return "unsupported"
    cosine = features.get("cosine", 0)
    if features.get("identifier_match") == 1:
        return "matched"
    if features.get("topic_only") and cosine < 0.72:
        return "topic_only"
    if model.startswith("bge-") and cosine >= 0.64:
        return "matched"
    if model == "all-MiniLM-L6-v2" and cosine >= 0.60:
        return "matched"
    if features.get("term_match") and features.get("coverage", 0) >= 0.13:
        return "matched"
    return "weak_match"
