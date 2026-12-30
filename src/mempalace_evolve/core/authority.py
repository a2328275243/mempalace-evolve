"""Evidence policy for local memory. Confidence and ranking are separate signals."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone

from mempalace_evolve.core.lifecycle import is_expired
from mempalace_evolve.exceptions import ValidationError

SOURCES = {
    "user": "用户记录",
    "user_edit": "用户更正",
    "code": "项目代码",
    "config": "配置文件",
    "test_run": "实测结果",
    "document": "导入文档",
    "assistant_summary": "自动摘要",
    "assistant_inference": "AI 推测",
    "note": "普通记录",
}
UNREVIEWED = {"assistant_summary", "assistant_inference"}
FACT = re.compile(r"^([^:=：\n]{2,64})\s*[:=：]\s*(\S[^\n]{0,300})$")
SETTING = re.compile(
    r"^(?P<key>[^，。！？?；;:=：\n]{0,40}?(?:数据库|框架|语言|技术栈|负责人|服务器|存储位置|联系人|"
    r"联系方式|会议室|会议地点|评审时间|交付日期|超时时间|端口号?|默认字体|配色|项目目录|接口地址|"
    r"database|framework|language|owner|endpoint|timeout|port))\s*"
    r"(?:目前|现在|当前|默认)?(?:设置为|设为|使用|采用|用|为|是|改用|改为|切换到|\bis\b|\buses?\b)\s*"
    r"(?P<value>[^，。！？?；;\n]{1,64})[。.!]?$",
    re.I,
)

FACT_ROOMS = {
    "config",
    "preferences",
    "decisions",
    "project",
    "architecture",
    "配置",
    "决策",
    "偏好",
    "项目",
}
BLOCKED = {"superseded", "stale", "rejected", "pending", "conflict", "disputed", "expired"}
RESUME = re.compile(
    r"(?i)^(?:(?:请|帮我|我们)?(?:继续|接着|恢复|接续)(?:一下)?(?:上次|之前|昨天|刚才|上回)?(?:的)?(?:任务|工作|进度|项目|开发|项目进度)?"
    r"|上次(?:做|进行)到哪(?:里|儿)?了?|(?:resume|continue)(?: (?:the |last )?(?:project|task|session|work))?)\s*[？?！!。.]?$"
)


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", str(value)).casefold().split())


def source(meta):
    origin = meta.get("source_type")
    if isinstance(origin, str) and origin in SOURCES:
        return origin
    if meta.get("source") in ("digest", "evolution"):
        return "assistant_summary"
    if meta.get("added_by") == "desktop_import":
        return "document"
    if meta.get("added_by") == "desktop":
        return "user"
    return "note"


def state(meta):
    if is_expired(meta):
        return "expired"
    status = meta.get("status", "active")
    if status == "rejected" or meta.get("verification") == "rejected":
        return "rejected"
    if status == "superseded":
        return status
    if status == "stale" or meta.get("stale") is True:
        return "stale"
    if meta.get("verification") == "confirmed" or meta.get("user_confirmed") is True:
        return "confirmed"
    if (
        source(meta) in UNREVIEWED
        or meta.get("verification") in ("unconfirmed", "pending")
        or status == "pending"
    ):
        return "pending"
    return "recorded"


def identity(room, text, meta):
    return (room, text, normalize(meta.get("fact_key", "")), normalize(meta.get("fact_scope", "")))


def provenance(meta):
    """Normalize explicit provenance. Existing unlabelled records remain usable."""
    if meta is not None and not isinstance(meta, dict):
        raise ValidationError("Memory metadata must be a dictionary")
    result = dict(meta or {})
    if result.get("share_policy", "inherit") not in ("inherit", "private", "shared"):
        raise ValidationError("Invalid sharing policy")
    if "source_type" in result and (
        not isinstance(result["source_type"], str) or result["source_type"] not in SOURCES
    ):
        raise ValidationError("Invalid source_type")
    if "verification" in result and result["verification"] not in (
        "recorded",
        "unconfirmed",
        "pending",
        "confirmed",
        "rejected",
    ):
        raise ValidationError("Invalid verification")
    if "user_confirmed" in result and type(result["user_confirmed"]) is not bool:
        raise ValidationError("user_confirmed must be a boolean")
    for field in ("fact_key", "fact_scope"):
        if field in result and (
            not isinstance(result[field], str)
            or not result[field].strip()
            or len(result[field]) > 120
        ):
            raise ValidationError("Invalid " + field)
    if result.get("user_confirmed") is True and result.get("verification") != "rejected":
        result["verification"] = "confirmed"
    if source(result) in UNREVIEWED and result.get("verification") != "confirmed":
        result.setdefault("verification", "unconfirmed")
    if result.get("verification") == "confirmed":
        result.setdefault("last_verified_at", now())
    return result


def count(meta, key):
    try:
        return max(0, int(meta.get(key, 0)))
    except (ValueError, TypeError, OverflowError):
        return 0


def rank_adjustment(meta):
    current = state(meta)
    if current == "pending":
        return -0.18
    if current in {"rejected", "expired"}:
        return -1.0
    if current in {"stale", "superseded"}:
        return 0.0
    base = (
        0.09
        if current == "confirmed"
        else {
            "code": 0.025,
            "config": 0.025,
            "test_run": 0.035,
            "user": 0.02,
            "user_edit": 0.035,
        }.get(source(meta), 0)
    )
    return base + min(0.06, 0.015 * count(meta, "useful_count"))


def fact(text, meta):
    """A declared single-valued key, or a short labelled assignment in a fact room."""
    explicit = meta.get("fact_key")
    key = normalize(explicit) if explicit else ""
    value = text
    if len(text) <= 380 and (pair := FACT.fullmatch(text.strip())) and not pair[2].startswith("//"):
        if not key and meta.get("room") in FACT_ROOMS:
            key = normalize(pair[1])
        if key and normalize(pair[1]) == key:
            value = pair[2]
    if not key and len(text) <= 120 and meta.get("room") in FACT_ROOMS:
        natural = SETTING.fullmatch(text.strip())
        if natural:
            key = normalize(natural["key"])
            value = natural["value"].rstrip(".")
    if not key:
        return None
    # Preserve case and interior whitespace in values such as paths and code.
    identity = (
        meta.get("wing"),
        meta.get("room", "general"),
        normalize(meta.get("fact_scope", "")),
        key,
    )
    return identity, unicodedata.normalize("NFC", value).strip()


def evidence(row):
    m = row["metadata"]
    return {
        "source_type": source(m),
        "verification": state(m),
        "status": row.get("review", state(m)),
        "fact_key": m.get("fact_key", ""),
        "fact_scope": m.get("fact_scope", ""),
        "last_verified_at": m.get("last_verified_at", ""),
        "conflict_id": row.get("conflict_id", ""),
        "revision": revision(row),
    }


def revision(row):
    m = row["metadata"]
    return digest(
        [
            row["id"],
            row["content"],
            *[
                m.get(k)
                for k in (
                    "wing",
                    "room",
                    "updated_at",
                    "filed_at",
                    "fact_key",
                    "fact_scope",
                    "verification",
                    "source_type",
                    "status",
                    "superseded_by_id",
                    "last_verified_at",
                    "user_confirmed",
                    "stale",
                    "expire_at",
                    "share_policy",
                )
            ],
        ]
    )


def annotate(rows):
    """Group incompatible values before ranking. Never join across project/room/scope."""
    groups = defaultdict(list)
    for row in rows:
        m = row["metadata"]
        row["review"] = state(m)
        if row["review"] in {"expired", "superseded", "rejected", "stale"}:
            continue
        item = fact(row["content"], m)
        if item:
            identity, value = item
            groups[identity].append((value, row))
    problems = []
    for identity, items in groups.items():
        if len({value for value, _ in items}) < 2:
            continue
        token = digest(sorted(revision(r) for _, r in items))
        verified = {v for v, r in items if r["review"] == "confirmed"}
        ordinary = {v for v, r in items if r["review"] != "pending"}
        preferred = verified if len(verified) == 1 else ordinary
        winner = next(iter(preferred)) if len(preferred) == 1 else None
        for value, row in items:
            row["conflict_id"] = token
            if value != winner:
                row["review"] = "disputed" if winner is not None else "conflict"
        problems.append(
            {
                "conflict_id": token,
                "room": identity[1],
                "scope": identity[2],
                "key": identity[3],
                "resolved_by_trust": winner is not None,
                "items": [
                    {"id": r["id"], "content": r["content"], **evidence(r)}
                    for _, r in sorted(items, key=lambda x: x[1]["id"])
                ],
            }
        )
    return sorted(problems, key=lambda p: (p["room"], p["key"], p["scope"]))


def correct_metadata(meta, *, by_user=True):
    """A replacement starts a new validity interval, with no inherited endorsements."""
    stamp = now()
    meta.update(
        status="active",
        versioned=True,
        stale=False,
        valid_from=stamp,
        updated_at=stamp,
        last_accessed=stamp,
        correction_count=count(meta, "correction_count") + 1,
        useful_count=0,
        last_verified_at=stamp if by_user else "",
        verification="confirmed" if by_user else "recorded",
        user_confirmed=by_user,
        source_type="user_edit" if by_user else "note",
    )
    for k in ("superseded_by", "superseded_at", "superseded_by_id", "valid_to", "last_useful_at"):
        if k in meta:
            meta[k] = None


def retire(successor, when):
    return {
        "status": "superseded",
        "superseded_by_id": successor,
        "superseded_at": when,
        "valid_to": when,
    }


def scoped_candidates(rows, query):
    """Honor explicit applicability labels within the same named fact.

    Without an exact scope request, keep each alternative visible with its label.
    """
    normalized = normalize(query)
    keyed = {}
    selected = defaultdict(set)
    for row in rows:
        meta = row["metadata"]
        if not meta.get("fact_scope"):
            continue
        identified = fact(row["content"], meta)
        if not identified:
            continue
        (wing, room, scope, key), _ = identified
        family = (wing, room, key)
        keyed[row["id"]] = (family, scope)
        if scope and (
            re.search(r"(?<![a-z0-9])" + re.escape(scope) + r"(?![a-z0-9])", normalized)
            if scope.isascii()
            else scope in normalized
        ):
            selected[family].add(scope)
    if not selected:
        return rows
    return [
        r
        for r in rows
        if r["id"] not in keyed
        or keyed[r["id"]][0] not in selected
        or keyed[r["id"]][1] in selected[keyed[r["id"]][0]]
    ]
