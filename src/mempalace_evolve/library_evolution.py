"""Local, reviewable evolution rules. Automatic mode only changes recall weights."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import unicodedata
from collections import Counter
from datetime import date
from uuid import uuid4

from .core.lifecycle import is_expired
from .library import _archive, _check, _db, _event, _local_date, _now, _restore

# Names in structured facts such as "数据库：SQLite" can signal a changed
# decision. Keep both versions; users explicitly choose whether to downrank.
_FACT = re.compile(r"^([^:=：\n]{2,48})\s*[:=：]\s*(\S[^\n]{0,220})$")
_AUTOMATIC = {"favorite", "frequent", "stale", "noise"}
_AUTO_INTERVAL = 3600


def _number(value, default=0.0):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (ValueError, TypeError, OverflowError):
        return default


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _revision(record):
    """Reads can update SDK counters. Only edits should invalidate undo."""
    key, body, meta = record
    counters = {"last_accessed", "recall_count", "cross_wing_hits"}
    return _digest((key, body, {k: v for k, v in meta.items() if k not in counters}))


def _records(store):
    data = store.collection.get(where={"wing": store.wing}, include=["documents", "metadatas"])
    return {
        key: (key, text, meta)
        for key, text, meta in zip(data["ids"], data["documents"], data["metadatas"])
        if meta.get("wing") == store.wing
    }


def _proposal(record, kind, title, reason, score=None):
    key, text, meta = record
    old = _number(meta.get("enhanced_importance", meta.get("importance")), 0.5)
    if score is None:
        action = "移入回收站"
    elif (kind in {"frequent", "favorite"} and score > old) or (
        kind not in {"frequent", "favorite"} and score < old
    ):
        action = f"权重 {old:.2f} → {score:.2f}"
    else:
        return None
    return {
        "id": key,
        "kind": kind,
        "title": title,
        "content": text[:240],
        "room": meta.get("room", "general"),
        "reason": reason,
        "action": action,
        "score": score,
    }


def _analyze(records):
    ordered = sorted(
        records.values(),
        key=lambda row: (str(row[2].get("updated_at") or row[2].get("filed_at") or ""), row[0]),
        reverse=True,
    )
    newest = {}
    originals = {}
    for key, text, meta in ordered:
        if is_expired(meta):
            continue
        room = meta.get("room", "general")
        fact = _FACT.fullmatch(text.strip())
        if fact and not fact[2].startswith("//"):
            newest.setdefault((room, fact[1].strip().casefold()), fact[2].strip())
        # Prefer a favorite over an unstarred duplicate. Do not collapse
        # punctuation, whitespace inside a sentence or case in source code.
        identity = room, unicodedata.normalize("NFC", text.strip())
        if identity not in originals or meta.get("favorite"):
            originals[identity] = key

    for record in ordered:
        key, text, meta = record
        room = meta.get("room", "general")
        normalized = unicodedata.normalize("NFC", text.strip())
        recalled = max(_number(meta.get("recall_count")), _number(meta.get("useful_count")))
        accessed = _local_date(meta.get("last_accessed") or meta.get("filed_at"))
        days = (date.today() - accessed).days if accessed else 0
        fact = _FACT.fullmatch(text.strip())
        other = newest.get((room, fact[1].strip().casefold())) if fact else None
        if is_expired(meta):
            yield _proposal(record, "expired", "已过期", "已超过有效期，检索不会返回这条记忆。")
        elif meta.get("favorite"):
            yield _proposal(record, "favorite", "优先收藏", "已收藏，检索时提高优先级。", 0.9)
        elif (
            originals[room, normalized] != key
            and not meta.get("versioned")
            and meta.get("status") != "superseded"
        ):
            yield _proposal(
                record, "duplicate", "重复记忆", "同分类已有相同内容，优先保留收藏或较新的记录。"
            )
        elif meta.get("status") == "superseded":
            yield _proposal(
                record, "conflict", "旧版事实", "已被标记为替代，降低召回权重并保留原文。", 0.15
            )
        elif other and fact[2].strip() != other:
            yield _proposal(
                record,
                "conflict",
                "可能存在冲突",
                f"同分类较新的「{fact[1]}」为「{other[:64]}」。确认过时才降权。",
                0.15,
            )
        elif recalled >= 3:
            yield _proposal(
                record,
                "frequent",
                "常用记忆",
                f"已收获 {int(recalled)} 次有用反馈或复习记录，提高优先级。",
                0.8,
            )
        elif days >= 90 or meta.get("status") == "stale":
            yield _proposal(
                record, "stale", "长期未用", "已标记陈旧，或至少 90 天未访问。仅降低权重。", 0.35
            )
        elif not re.search(r"\w", normalized) or normalized.casefold() in {
            "ok",
            "test",
            "测试",
            "收到",
            "好的",
            "嗯",
        }:
            yield _proposal(
                record,
                "noise",
                "简短占位内容",
                "疑似测试内容或简单应答。保留原文并降低权重。",
                0.25,
            )


def _plan(store):
    records = _records(store)
    items = [p for p in _analyze(records) if p]
    # Reject old previews after edits, including changes beyond the displayed excerpt.
    token = _digest([(p, _revision(records[p["id"]])) for p in items])
    return records, items, token


def _can_undo(changes, records, archived):
    for edit in changes:
        key = edit["id"]
        if "trash" in edit:
            if edit["trash"] not in archived or key in records:
                return False
        elif key not in records or _revision(records[key]) != edit["after"]:
            return False
    return bool(changes)


def _preview(store):
    records, items, token = _plan(store)
    with _db(store) as db:
        auto = db.execute("SELECT auto FROM settings WHERE wing=?", (store.wing,)).fetchone()
        archived = {r["id"] for r in db.execute("SELECT id FROM trash WHERE wing=?", (store.wing,))}
        logs = []
        for row in db.execute(
            "SELECT * FROM runs WHERE wing=? ORDER BY time DESC LIMIT 30", (store.wing,)
        ):
            changes = json.loads(row["changes"])
            logs.append(
                {
                    "id": row["id"],
                    "time": row["time"],
                    "message": row["message"],
                    "count": len(changes),
                    "undone": bool(row["undone"]),
                    "can_undo": not row["undone"] and _can_undo(changes, records, archived),
                }
            )
    return {
        "items": items,
        "token": token,
        "count": len(items),
        "logs": logs,
        "auto": bool(auto and auto["auto"]),
    }


def _log(store, title, changes):
    summary = Counter(c["title"] for c in changes)
    message = title + " · " + "、".join(f"{name} {num} 条" for name, num in summary.items())
    run_id = uuid4().hex
    with _db(store) as db:
        db.execute(
            "INSERT INTO runs(id,wing,time,message,changes) VALUES(?,?,?,?,?)",
            (run_id, store.wing, _now(), message, json.dumps(changes, ensure_ascii=False)),
        )
        _event(db, store.wing, title, f"{len(changes)} 条记忆")
    return {"id": run_id, "message": message, "count": len(changes)}


def _apply(store, request, *, auto=False):
    records, items, token = _plan(store)
    _check(request.get("token", token) == token, "预览已失效，请刷新并重新确认。")
    if auto:
        items = [p for p in items if p["kind"] in _AUTOMATIC and p["score"] is not None]
    elif "ids" in request:
        ids = request["ids"]
        _check(isinstance(ids, list) and all(isinstance(k, str) for k in ids), "请选择有效的建议。")
        selected = set(ids)
        items = [p for p in items if p["id"] in selected]
        _check(len(items) == len(selected), "建议已变化，请刷新并重新选择。")

    if not items:
        return {"count": 0, "message": "当前没有需要处理的建议。"}
    changes = []
    try:
        for p in items:
            key = p["id"]
            fact = records[key]
            change = {"id": key, "title": p["title"]}
            if p["score"] is None:
                change["trash"] = _archive(store, fact, p["title"])
            else:
                score = p["score"]
                change["before"] = fact[2].get("enhanced_importance")
                store.collection.update(ids=[key], metadatas=[{"enhanced_importance": score}])
                change["after"] = _revision(
                    (key, fact[1], {**fact[2], "enhanced_importance": score})
                )
            changes.append(change)
    except Exception:
        if changes:
            _log(store, "进化部分完成", changes)
        raise
    return _log(store, "自动评分" if auto else "手动进化", changes)


def _undo(store, run_id):
    records = _records(store)
    with _db(store) as db:
        run = db.execute(
            "SELECT * FROM runs WHERE wing=? AND id=?", (store.wing, run_id)
        ).fetchone()
        _check(run is not None and not run["undone"], "未找到可撤销的进化记录。")
        changes = json.loads(run["changes"])
        archived = {r["id"] for r in db.execute("SELECT id FROM trash WHERE wing=?", (store.wing,))}
    _check(_can_undo(changes, records, archived), "相关记忆已更改，无法撤销以免覆盖新内容。")
    for edit in changes:
        if "trash" in edit:
            _restore(store, edit["trash"], undo=True)
        else:
            store.collection.update(
                ids=[edit["id"]], metadatas=[{"enhanced_importance": edit["before"]}]
            )
    with _db(store) as db:
        db.execute("UPDATE runs SET undone=1 WHERE wing=? AND id=?", (store.wing, run_id))
        _event(db, store.wing, "撤销进化", f"{len(changes)} 条记忆")
    return {"count": len(changes), "message": f"已撤销本次进化，共 {len(changes)} 条。"}


def automatic(store):
    """Rate-limit safe scoring on list requests. No timer or network calls."""
    with _db(store) as db:
        row = db.execute("SELECT * FROM settings WHERE wing=?", (store.wing,)).fetchone()
        if not row or not row["auto"] or time.time() - (row["last_auto"] or 0) < _AUTO_INTERVAL:
            return None
        db.execute("UPDATE settings SET last_auto=? WHERE wing=?", (time.time(), store.wing))
    return _apply(store, {}, auto=True)


def evolve(store, request):
    """Preview, apply or undo a local evolution plan."""
    if request["op"] == "evolution":
        return _preview(store)
    if request["op"] == "undo_evolve":
        return _undo(store, request.get("id"))
    if "auto" in request:
        enabled = request["auto"]
        _check(isinstance(enabled, bool), "自动评分开关无效。")
        with _db(store) as db:
            db.execute(
                "INSERT OR REPLACE INTO settings(wing, auto) VALUES(?,?)", (store.wing, enabled)
            )
            _event(db, store.wing, "自动评分", "已开启" if enabled else "已关闭")
        return {
            "count": 0,
            "auto": enabled,
            "message": "已开启自动评分。" if enabled else "已关闭自动评分。",
        }
    return _apply(store, request)
