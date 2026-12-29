"""Conservative replacement of a fact. Similarity alone cannot prove a change."""

from __future__ import annotations

import re

_HYPOTHETICAL = re.compile(
    r"提议|建议|计划|打算|考虑|草案|假如|是否|如果|尚未|暂未|备选|候选|未通过|拟将|试试|尝试|可能|[?？]"
    r"|\b(?:proposal|proposed|might|maybe|could|consider|if|draft|pending)\b",
    re.I,
)
_SETTING = re.compile(
    r"(?P<subject>.+?)(?P<verb>改为|改用|改成|调整为|更新为|切换到|设置为|设为|使用|采用|为|是|用|=|：|:)"
    r"(?P<value>.+)"
)
_CHANGE = re.compile(r"改为|改用|改成|调整为|更新为|切换到")
_SCALAR = re.compile(
    r"(\d+(?:\.\d+)?)\s*(毫秒|秒钟?|分钟|小时|天|周|个月|年|次|个|%|ms|s|min|h|kb|mb|gb|mib|gib)?",
    re.I,
)
_POLICY = re.compile(r"(不允许|允许|禁止|不得|不可以|可以|不能|必须|无需)")
_NEGATE = re.compile(r"(?:不再|禁止|不用|取消|取代|替换|弃用|废弃|停用)(?:使用|采用|用)?\s*")
_NOTE = re.compile(r"(?:方案|模式|方式|格式)$")


def replaces(old: str, new: str) -> bool:
    """Require an explicit correction or a narrowly matched single setting.

    Operate on short, self-contained declarations only. Long, conditional or
    ambiguous notes remain separate. The author can always revise by ID.
    """
    if not old or not new or max(len(old), len(new)) > 240:
        return False
    a, b = (s.strip().rstrip("。.!！").strip() for s in (old, new))
    if a == b or _HYPOTHETICAL.search(b) or any(t in a + b for t in ("。", "\n", "；", ";")):
        return False
    # All the surrounding text must agree when a permission is reversed.
    p, q = _POLICY.split(a), _POLICY.split(b)
    if len(p) == len(q) == 3 and p[::2] == q[::2] and len(p[0] + p[2]) >= 4:
        if {p[1], q[1]} <= {"允许", "可以", "不允许", "禁止", "不得", "不可以", "不能"}:
            return (p[1] in {"允许", "可以"}) != (q[1] in {"允许", "可以"})
        return {p[1], q[1]} == {"必须", "无需"}

    before, after = _SETTING.fullmatch(a), _SETTING.fullmatch(b)
    if not before or not after:
        return False
    subject = before["subject"].strip()
    if len(subject) < 2 or subject != after["subject"].strip():
        return False
    old_value, new_value = before["value"].strip(), after["value"].strip()
    if old_value == new_value or "，" in old_value or "," in old_value:
        return False
    if _CHANGE.fullmatch(after["verb"]):
        return True
    x, y = _SCALAR.fullmatch(old_value), _SCALAR.fullmatch(new_value)
    if x and y and x[2] == y[2]:
        return True
    # "认证用 JWT 不用 Session" explicitly rejects the old option.
    option = _NOTE.sub("", old_value).strip()
    return len(option) >= 2 and any(
        _NOTE.sub("", new_value[m.end() :]).strip() == option for m in _NEGATE.finditer(new_value)
    )


def clear_legacy_previews(collection, wing: str, deleted: dict) -> None:
    """Forget v0.5.1 replacement previews as well as the source document.

    Only automatic supersession annotations in the same wing and room are
    eligible. Keep the old fact historical: forgetting a replacement does
    not reinstate its predecessor.
    """
    previews = {
        (meta.get("room"), text[:100])
        for text, meta in zip(deleted["documents"], deleted["metadatas"])
        if text and meta and meta.get("wing") == wing
    }
    if not previews:
        return
    older = collection.get(
        where={"$and": [{"wing": wing}, {"status": "superseded"}]},
        include=["metadatas"],
    )
    keys = [
        key
        for key, meta in zip(older["ids"], older["metadatas"])
        if meta
        and meta.get("wing") == wing
        and meta.get("superseded_at")
        and (meta.get("room"), meta.get("superseded_by")) in previews
        and key not in deleted["ids"]
    ]
    if keys:
        collection.update(ids=keys, metadatas=[{"superseded_by": ""} for _ in keys])
