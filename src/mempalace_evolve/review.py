"""Resolution of competing notes and time-ordered revisions in a single project."""

from __future__ import annotations

from collections import defaultdict
import json

from .core import authority as auth
from .core.lifecycle import is_expired
from .exceptions import ValidationError
from .library import _db, _event
from .workspace import name, projects, store_for, strict_wings, usage


def records(palace, *, room=None):
    where = {"wing": palace.wing}
    if room:
        where = {"$and": [where, {"room": room}]}
    got = palace._get_collection().get(where=where, include=["documents", "metadatas"])
    return [
        {"id": k, "content": t, "metadata": m, "room": m.get("room", "general")}
        for k, t, m in zip(got["ids"], got["documents"], got["metadatas"])
        if m and m.get("wing") == palace.wing and not is_expired(m)
    ]


def lookup(palace, key):
    if not isinstance(key, str) or not key:
        raise ValidationError("需要当前项目的有效记忆。")
    batch = palace._get_collection().get(
        ids=[key], where={"wing": palace.wing}, include=["documents", "metadatas"]
    )
    if (
        not batch["ids"]
        or batch["metadatas"][0].get("wing") != palace.wing
        or is_expired(batch["metadatas"][0])
    ):
        raise ValidationError("这条记忆已不可用。")
    meta = batch["metadatas"][0]
    return {
        "id": key,
        "content": batch["documents"][0],
        "metadata": meta,
        "room": meta.get("room", "general"),
    }


def timeline(palace, key):
    item = lookup(palace, key)
    all_rows = records(palace)
    return chain(item, all_rows)


def chain(item, rows):
    """Follow both old forward links and newer chain IDs; cycles cannot loop forever."""
    by_id = {r["id"]: r for r in rows}
    links = defaultdict(set)
    for row in rows:
        m = row["metadata"]
        parent = m.get("superseded_by_id")
        # Before 0.5.2 the successor was stored as the first 100 characters.
        # Link such a hint only if it identifies a unique record in the room.
        if (
            not parent
            and m.get("status") == "superseded"
            and m.get("superseded_by")
            and m.get("superseded_at")
        ):
            possible = [
                r["id"]
                for r in rows
                if r["id"] != row["id"]
                and r["room"] == row["room"]
                and r["content"][:100] == m["superseded_by"]
            ]
            if len(possible) == 1:
                parent = possible[0]
        if parent in by_id:
            links[row["id"]].add(parent)
            links[parent].add(row["id"])
        cid = m.get("chain_id")
        if cid:
            group = ("chain", str(cid))
            links[row["id"]].add(group)
            links[group].add(row["id"])
    seen = set()
    todo = [item["id"]]
    while todo:
        current = todo.pop()
        if current not in seen:
            seen.add(current)
            todo.extend(links[current] - seen)
    return sorted((by_id[k] for k in seen if k in by_id), key=lambda r: r["id"])


def active_successor(palace, old):
    candidates = [
        r for r in timeline(palace, old) if auth.state(r["metadata"]) in ("confirmed", "recorded")
    ]
    return candidates[0] if len(candidates) == 1 else None


def history(palace, key):
    rows = timeline(palace, key)
    versions = []

    def append(k, body, meta, end, reason, seq=None):
        start = meta.get("valid_from") or meta.get("updated_at") or meta.get("filed_at", "")
        versions.append(
            {
                "id": k,
                "content": body,
                "source_type": auth.source(meta),
                "verification": auth.state(meta),
                "from": start,
                "to": end or "",
                "reason": reason,
                "superseded_by_id": meta.get("superseded_by_id", ""),
                "version_id": auth.digest([palace.wing, k, body, start, end, seq]),
                "current": seq is None and auth.state(meta) in ("confirmed", "recorded"),
            }
        )

    with _db(store_for(palace)) as db:
        for record in rows:
            m = record["metadata"]
            for row in db.execute(
                "SELECT * FROM versions WHERE wing=? AND key=? AND archived='' ORDER BY version",
                (palace.wing, record["id"]),
            ):
                meta = json.loads(row["meta"])
                if meta.get("wing") == palace.wing and not is_expired(meta):
                    append(
                        record["id"],
                        row["body"],
                        meta,
                        row["saved_at"],
                        row["reason"],
                        row["version"],
                    )
            append(
                record["id"],
                record["content"],
                m,
                m.get("valid_to") or m.get("superseded_at"),
                "被替代" if m.get("status") == "superseded" else m.get("change_reason", "写入"),
            )
    versions.sort(key=lambda r: (str(r["from"]), str(r["to"]), r["version_id"]), reverse=True)
    revision = auth.digest([auth.revision(r) for r in rows])
    return {"wing": palace.wing, "items": versions, "count": len(versions), "revision": revision}


def restore(palace, key, version_id, expected_revision):
    sequence = history(palace, key)
    target = next((r for r in sequence["items"] if r["version_id"] == version_id), None)
    current = [r for r in sequence["items"] if r["current"]]
    if not target or sequence["revision"] != expected_revision or len(current) != 1:
        return {"updated": False, "reason": "changed"}
    current = current[0]
    ok = palace.revise(current["id"], target["content"], expected_content=current["content"])
    return {"updated": ok, "id": current["id"]}


def pending(palace):
    rows = records(palace)
    conflicts = auth.annotate(rows)
    questions = [
        {"id": r["id"], "room": r["room"], "content": r["content"], **auth.evidence(r)}
        for r in rows
        if r["review"] in {"pending", "stale", "rejected"} and not r.get("conflict_id")
    ]
    return {"conflicts": conflicts, "review": questions, "wing": palace.wing}


def resolve(palace, token, choice):
    # The token binds the exact set of active versions. A new contender or
    # intervening edit invalidates a decision made from an older screen.
    problem = next((p for p in pending(palace)["conflicts"] if p["conflict_id"] == token), None)
    if problem is None or choice not in {item["id"] for item in problem["items"]}:
        return {"updated": False, "reason": "changed"}
    when = auth.now()
    ids = []
    updates = []
    for item in problem["items"]:
        k = item["id"]
        ids.append(k)
        if k == choice:
            updates.append(
                {
                    "verification": "confirmed",
                    "versioned": True,
                    "user_confirmed": True,
                    "status": "active",
                    "last_verified_at": when,
                    "last_accessed": when,
                    "stale": False,
                }
            )
        else:
            updates.append(auth.retire(choice, when))
    remove_derived(palace, [k for k in ids if k != choice])
    palace._get_collection().update(ids=ids, metadatas=updates)
    palace.advanced_query.index.invalidate(ids)
    with _db(store_for(palace)) as db:
        _event(db, palace.wing, "确认项目决定", f"复核 {len(ids)} 条")
    return {"updated": True, "id": choice, "retired": len(ids) - 1}


def info(palace, key):
    row = lookup(palace, key)
    meta = row["metadata"]
    if auth.fact(row["content"], meta):
        group = records(palace, room=row["room"])
        auth.annotate(group)
        row = next(item for item in group if item["id"] == key)
    return {
        "id": key,
        "room": row["room"],
        **auth.evidence(row),
        **usage(palace, key),
        "share_policy": meta.get("share_policy", "inherit"),
        **{
            name: auth.count(meta, name)
            for name in ("useful_count", "correction_count", "rejection_count")
        },
    }


def feedback(palace, key, action, expected_revision=None):
    row = lookup(palace, key)
    m = row["metadata"]
    if expected_revision is not None and auth.revision(row) != expected_revision:
        return {"updated": False, "reason": "changed"}
    if auth.state(m) == "superseded":
        raise ValidationError("历史记录需要通过版本链恢复。")
    when = auth.now()
    if action == "useful":
        if auth.state(m) not in {"recorded", "confirmed"}:
            raise ValidationError("请先确认这条记忆。")
        update = {
            "useful_count": auth.count(m, "useful_count") + 1,
            "last_useful_at": when,
            "last_accessed": when,
        }
    elif action == "reject":
        update = {
            "verification": "rejected",
            "user_confirmed": False,
            "last_verified_at": when,
            "rejection_count": auth.count(m, "rejection_count") + 1,
        }
    elif action == "confirm":
        update = {
            "verification": "confirmed",
            "status": "active",
            "user_confirmed": True,
            "stale": False,
            "last_verified_at": when,
            "last_accessed": when,
        }
    else:
        raise ValidationError("反馈操作无效。")
    if action == "reject":
        remove_derived(palace, [key])
    palace._get_collection().update(ids=[key], metadatas=[update])
    with _db(store_for(palace)) as db:
        _event(
            db,
            palace.wing,
            {"confirm": "确认记忆", "useful": "标为有用", "reject": "否定记忆"}[action],
        )
    return {"updated": True, **info(palace, key)}


def share(palace, key, policy, expected_revision=None):
    item = lookup(palace, key)
    if expected_revision is not None and expected_revision != auth.revision(item):
        return {"updated": False, "reason": "changed"}
    if policy not in ("private", "inherit", "shared"):
        raise ValidationError("共享范围无效。")
    if policy == "shared" and (
        palace.wing in strict_wings(palace.path) or auth.state(item["metadata"]) in auth.BLOCKED
    ):
        raise ValidationError("严格隔离项目或待确认记录不能共享。")
    if policy == "private":
        remove_derived(palace, [key])
    palace._get_collection().update(ids=[key], metadatas=[{"share_policy": policy}])
    return {"updated": True, "id": key, "share_policy": policy}


def move(palace, key, target, expected_revision=None):
    """Move an entire chain. Synthetic IDs and version rows stay stable."""
    target = name(target)
    if target == palace.wing or target not in {p["wing"] for p in projects(palace)}:
        raise ValidationError("请先选择另一个已有项目。")
    item = lookup(palace, key)
    if expected_revision is not None and expected_revision != auth.revision(item):
        return {"updated": False, "reason": "changed"}
    rows = timeline(palace, key)
    ids = [r["id"] for r in rows]
    bodies = {(r["room"], r["content"]) for r in rows}
    collection = palace._get_collection()
    other = collection.get(where={"wing": target}, include=["documents", "metadatas"])
    if bodies.intersection(
        (m.get("room", "general"), body)
        for m, body in zip(other["metadatas"], other["documents"])
        if not is_expired(m)
    ):
        raise ValidationError("目标项目同一分类已有相同内容，未移动。")
    with _db(store_for(palace)) as db:
        for k in ids:
            versions = db.execute(
                "SELECT version,meta FROM versions WHERE key=? AND wing=? AND archived=''",
                (k, palace.wing),
            ).fetchall()
            for hist in versions:
                m = json.loads(hist["meta"])
                m.update(wing=target, share_policy="private")
                db.execute(
                    "UPDATE versions SET wing=?,meta=? WHERE version=?",
                    (target, json.dumps(m, ensure_ascii=False), hist["version"]),
                )
            db.execute(
                "UPDATE usage_counts SET wing=? WHERE wing=? AND key=?", (target, palace.wing, k)
            )
        remove_derived(palace, ids)
        _event(db, palace.wing, "移出记忆", f"{len(ids)} 条")
        _event(db, target, "移入记忆", f"{len(ids)} 条")
        collection.update(
            ids=ids, metadatas=[{"wing": target, "share_policy": "private"} for _ in ids]
        )
    palace.advanced_query.index.invalidate(ids)
    return {"updated": True, "wing": target, "moved": len(ids), "id": key}


def set_scope(palace, key, fact_key, fact_scope, expected):
    row = lookup(palace, key)
    if not expected or auth.revision(row) != expected:
        return {"updated": False, "reason": "changed"}
    if not all(
        isinstance(s, str) and len(s) <= 120 and "\x00" not in s for s in (fact_key, fact_scope)
    ):
        raise ValidationError("请检查事实名和条件，每项最多 120 字。")
    if row["metadata"].get("status") == "superseded":
        raise ValidationError("历史版本不能改动适用条件。")
    updated = {
        "fact_key": fact_key.strip() or None,
        "fact_scope": fact_scope.strip() or None,
        "updated_at": auth.now(),
    }
    palace._get_collection().update(ids=[key], metadatas=[updated])
    return {"updated": True, "id": key}


def remove_derived(palace, keys):
    """Drop only claims made by automatic consolidation from the affected IDs.

    Manual graph facts have no such provenance and remain independently editable.
    """
    from .workspace import graph_path

    if not keys or not graph_path(palace).is_file():
        return
    graph = palace._get_kg()
    with graph._get_conn() as db:
        db.executemany(
            "DELETE FROM triples WHERE source_closet=? AND source_file='auto-consolidation'",
            [(key,) for key in keys],
        )
    graph._query_cache.invalidate()
