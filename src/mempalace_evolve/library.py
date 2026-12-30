"""Desktop library history, trash, and analytics for the current wing.

The local service serializes requests. Short-lived journal connections allow
the same directory to be snapshotted and replaced by the backup service.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from .core.lifecycle import is_expired


@contextmanager
def _db(store):
    with closing(sqlite3.connect(store.palace.path / "library.sqlite3", timeout=10)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS versions(
                version INTEGER PRIMARY KEY, wing TEXT NOT NULL, key TEXT NOT NULL,
                saved_at TEXT NOT NULL, reason TEXT NOT NULL, body TEXT NOT NULL,
                meta TEXT NOT NULL, archived TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS versions_key ON versions(wing, key, archived);
            CREATE TABLE IF NOT EXISTS trash(
                id TEXT PRIMARY KEY, wing TEXT NOT NULL, key TEXT NOT NULL,
                deleted_at TEXT NOT NULL, reason TEXT NOT NULL, body TEXT NOT NULL,
                meta TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS trash_wing ON trash(wing, deleted_at);
            CREATE TABLE IF NOT EXISTS activity(
                seq INTEGER PRIMARY KEY, wing TEXT NOT NULL, time TEXT NOT NULL,
                action TEXT NOT NULL, content TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS activity_wing ON activity(wing, time);
            CREATE TABLE IF NOT EXISTS settings(
                wing TEXT PRIMARY KEY, auto INTEGER NOT NULL DEFAULT 0, last_auto REAL
            );
            CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, wing TEXT NOT NULL, time TEXT NOT NULL,
                message TEXT NOT NULL, changes TEXT NOT NULL, undone INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS runs_wing ON runs(wing, time);
            CREATE TABLE IF NOT EXISTS projects(
                wing TEXT PRIMARY KEY, strict INTEGER NOT NULL DEFAULT 0,
                created TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS desktop_selection(
                slot INTEGER PRIMARY KEY CHECK(slot=1), wing TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS checkpoints(
                wing TEXT PRIMARY KEY, revision TEXT NOT NULL, saved_at TEXT NOT NULL,
                fields TEXT NOT NULL, origin TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS usage_counts(
                wing TEXT NOT NULL, key TEXT NOT NULL, retrievals INTEGER NOT NULL DEFAULT 0,
                injections INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(wing,key)
            );
        """)
        with db:
            yield db


def _now():
    return datetime.now(timezone.utc).isoformat()


def _check(condition, message):
    if not condition:
        from .desktop import DesktopError

        raise DesktopError(message)


def _event(db, wing, action, content=""):
    db.execute(
        "INSERT INTO activity(wing,time,action,content) VALUES (?,?,?,?)",
        (wing, _now(), action, str(content)[:140]),
    )


def record_activity(store, action: str, content: str = "") -> None:
    """Record a short activity description, never a copy of the note or query."""
    try:
        with _db(store) as db:
            _event(db, store.wing, action, content)
    except (sqlite3.Error, OSError):
        logging.getLogger(__name__).warning("Could not record desktop activity", exc_info=True)


@contextmanager
def editing(store, key: str, text: str, meta: dict, reason: str = "编辑前"):
    """Commit a revision only for a successful change to a user-editable field."""
    from .desktop import _item

    _, body, before = store._get(key)
    old, new = _item(key, body, before), _item(key, text, meta)
    if all(old[k] == new[k] for k in ("content", "room", "tags", "favorite")):
        yield
        return
    with _db(store) as db:
        db.execute(
            "INSERT INTO versions(wing,key,saved_at,reason,body,meta) VALUES (?,?,?,?,?,?)",
            (store.wing, key, _now(), reason, body, json.dumps(before, ensure_ascii=False)),
        )
        yield


@contextmanager
def forgetting(store, keys):
    """Prevent a later note with the same deterministic ID inheriting deleted revisions."""
    if not (store.palace.path / "library.sqlite3").is_file():
        yield
        return
    with _db(store) as db:
        db.executemany(
            "DELETE FROM versions WHERE wing=? AND key=? AND archived=''",
            [(store.wing, key) for key in keys],
        )
        db.executemany(
            "DELETE FROM usage_counts WHERE wing=? AND key=?", [(store.wing, key) for key in keys]
        )
        yield


def _history(store, key):
    from .desktop import _item

    store._get(key)
    with _db(store) as db:
        rows = db.execute(
            """SELECT * FROM versions WHERE wing=? AND key=? AND archived=''
               ORDER BY version DESC""",
            (store.wing, key),
        )
        items = [
            {
                **_item(key, row["body"], json.loads(row["meta"])),
                "version": row["version"],
                "saved_at": row["saved_at"],
                "reason": row["reason"],
            }
            for row in rows
        ]
    return {"count": len(items), "items": items}


def _unique(store, body, room, exclude=None):
    candidates = store.collection.get(
        where={"$and": [{"wing": store.wing}, {"room": room}]},
        where_document={"$contains": body},
        include=["documents", "metadatas"],
    )
    chain_ids = None
    for k, text, meta in zip(candidates["ids"], candidates["documents"], candidates["metadatas"]):
        if k == exclude or text != body or is_expired(meta):
            continue
        if exclude and meta.get("status") == "superseded":
            from .review import timeline

            if chain_ids is None:
                chain_ids = {r["id"] for r in timeline(store.palace, exclude)}
            if k in chain_ids:
                continue
        _check(False, "此分类已有相同内容的记忆。请先调整内容或分类。")


def _revert(store, key, version):
    _check(type(version) is int, "请选择需要恢复的版本。")
    _, _, current = store._get(key)
    _check(current.get("status") != "superseded", "请从“版本与反馈”恢复这条历史记录。")
    with _db(store) as db:
        old = db.execute(
            "SELECT * FROM versions WHERE wing=? AND key=? AND version=? AND archived=''",
            (store.wing, key, version),
        ).fetchone()
    _check(old is not None, "找不到这个版本。")
    meta = json.loads(old["meta"])
    _check(meta.get("wing") == store.wing, "版本所属分组不匹配。")
    _unique(store, old["body"], meta.get("room", "general"), key)
    # Chroma merges metadata. Explicit nulls remove fields created after this version.
    meta.update({name: None for name in current if name not in meta})
    from .core.authority import correct_metadata, count

    meta["correction_count"] = count(current, "correction_count")
    correct_metadata(meta)
    meta["change_reason"] = "恢复版本"
    if is_expired(meta):
        meta["expire_at"] = None
    with editing(store, key, old["body"], meta, "恢复版本前"):
        from .review import remove_derived

        remove_derived(store.palace, [key])
        store.collection.update(ids=[key], documents=[old["body"]], metadatas=[meta])
    store.palace.advanced_query.index.invalidate([key])
    record_activity(store, "恢复历史版本", f"版本 {version}")
    return {"message": "已恢复该版本，原内容已保存在历史记录中。", "id": key}


def _archive(store, record, reason):
    key, body, meta = record
    _check(meta.get("wing") == store.wing, "记忆分组不匹配。")
    # A legacy SDK id may be reused while a previous generation is in trash.
    # Each deletion gets its own identity and its own chain of revisions.
    archive_id = uuid4().hex
    with _db(store) as db:
        db.execute(
            "INSERT INTO trash VALUES (?,?,?,?,?,?,?)",
            (
                archive_id,
                store.wing,
                key,
                _now(),
                reason,
                body,
                json.dumps(meta, ensure_ascii=False),
            ),
        )
        db.execute(
            "UPDATE versions SET archived=? WHERE wing=? AND key=? AND archived=''",
            (archive_id, store.wing, key),
        )
    # First commit the recovery copy. A crash can leave duplicates, not a lost note.
    try:
        _check(store.palace.forget(key), "未能移入回收站，请刷新重试。")
    except Exception:
        if store.collection.get(ids=[key], where={"wing": store.wing}, include=[])["ids"]:
            with _db(store) as db:
                _remove_entry(db, store.wing, archive_id, restore_key=key)
        raise
    return archive_id


def trash(store, key: str) -> dict:
    """Move a memory and its history to the recycle bin."""
    archive_id = _archive(store, store._get(key), "手动删除")
    record_activity(store, "移入回收站", "1 条记忆")
    return {"message": "已移入回收站。", "id": archive_id}


def _list_trash(store):
    from .desktop import _item

    items = []
    with _db(store) as db:
        for row in db.execute(
            "SELECT * FROM trash WHERE wing=? ORDER BY deleted_at DESC", (store.wing,)
        ):
            meta = json.loads(row["meta"])
            items.append(
                {
                    **_item(row["id"], row["body"], meta),
                    "original_id": row["key"],
                    "deleted_at": row["deleted_at"],
                    "reason": row["reason"],
                    "expired": is_expired(meta),
                }
            )
    return {"count": len(items), "items": items}


def _entry(db, wing, archive_id):
    row = db.execute("SELECT * FROM trash WHERE wing=? AND id=?", (wing, archive_id)).fetchone()
    _check(row is not None, "回收站中没有此记录，请刷新重试。")
    return row


def _remove_entry(db, wing, archive_id, restore_key=None):
    if restore_key:
        db.execute(
            "UPDATE versions SET key=?, archived='' WHERE wing=? AND archived=?",
            (restore_key, wing, archive_id),
        )
    else:
        db.execute("DELETE FROM versions WHERE wing=? AND archived=?", (wing, archive_id))
    db.execute("DELETE FROM trash WHERE wing=? AND id=?", (wing, archive_id))


def _restore(store, archive_id, *, undo=False):
    with _db(store) as db:
        row = _entry(db, store.wing, archive_id)
    key, body, meta = row["key"], row["body"], json.loads(row["meta"])
    _check(meta.get("wing") == store.wing, "回收记录所属分组不匹配。")
    if not undo:
        _unique(store, body, meta.get("room", "general"))
        meta["updated_at"] = _now()
        if is_expired(meta):
            meta.pop("expire_at", None)
    if store.collection.get(ids=[key], include=[])["ids"]:
        _check(not undo, "记忆 ID 已被重新使用，无法撤销。可在回收站单独恢复。")
        key = f"drawer_desktop_{uuid4().hex}"
    store.collection.add(ids=[key], documents=[body], metadatas=[meta])
    saved = store.collection.get(ids=[key], where={"wing": store.wing}, include=["documents"])
    _check(saved["documents"] == [body], "恢复失败，原记录仍在回收站。")
    with _db(store) as db:
        _remove_entry(db, store.wing, archive_id, key)
        if not undo:
            _event(db, store.wing, "从回收站恢复", "1 条记忆")
    return {"id": key, "message": "已恢复记忆及其历史版本。"}


def _purge(store, archive_id):
    with _db(store) as db:
        _entry(db, store.wing, archive_id)
        _remove_entry(db, store.wing, archive_id)
        _event(db, store.wing, "永久删除", "1 条记忆及其历史版本")
    return {"message": "已永久删除该记录及其历史版本。"}


def _local_date(stamp):
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone().date()
    except (ValueError, OSError, OverflowError):
        return None


def _storage_bytes(root):
    total = 0
    for path in root.rglob("*"):
        try:
            if not path.is_symlink() and path.is_file():
                total += path.stat().st_size
        except OSError:
            # The storage backend may have removed temporary files mid-scan.
            continue
    return total


def _dashboard(store):
    from .workspace import strict_wings
    from .desktop import _item

    now = date.today()
    counts, events, rooms = Counter(), Counter(), Counter()
    favorites = 0
    recent = []
    for record in store._records():
        note = _item(*record)
        rooms[note["room"]] += 1
        favorites += int(note["favorite"])
        counts[_local_date(note["created"])] += 1
        note["content"] = note["content"][:160]
        recent.append(note)
    recent.sort(key=lambda item: item["updated"], reverse=True)
    with _db(store) as db:
        trash_count = db.execute(
            "SELECT COUNT(*) FROM trash WHERE wing=?", (store.wing,)
        ).fetchone()[0]
        versions = db.execute(
            "SELECT COUNT(*) FROM versions WHERE wing=? AND archived=''", (store.wing,)
        ).fetchone()[0]
        activity = [
            dict(row)
            for row in db.execute(
                "SELECT time,action,content FROM activity WHERE wing=? ORDER BY seq DESC LIMIT 10",
                (store.wing,),
            )
        ]
        since = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        for row in db.execute(
            "SELECT time FROM activity WHERE wing=? AND time>=?", (store.wing, since)
        ):
            events[_local_date(row["time"])] += 1
    trend = [
        {
            "date": d.isoformat(),
            "label": d.strftime("%m/%d"),
            "count": counts[d],
            "events": events[d],
        }
        for d in (now - timedelta(days=i) for i in range(6, -1, -1))
    ]
    size = _storage_bytes(store.palace.path)
    return {
        "wing": store.wing,
        "strict": store.wing in strict_wings(store.palace.path),
        "count": sum(rooms.values()),
        "favorites": favorites,
        "trash": trash_count,
        "versions": versions,
        "room_count": len(rooms),
        "week_count": sum(day["count"] for day in trend),
        "week_events": sum(day["events"] for day in trend),
        "storage_bytes": size,
        "storage_mb": round(size / 1024**2, 2),
        "rooms": [{"name": name, "count": value} for name, value in rooms.most_common()],
        "trend": trend,
        "recent": recent[:5],
        "activity": activity,
    }


def auto_evolve(store):
    """On library access, run opted-in reversible scoring at most once per hour."""
    from .library_evolution import automatic

    if not (store.palace.path / "library.sqlite3").exists():
        return
    try:
        automatic(store)
    except Exception:
        # A background pass must not make the user's existing notes inaccessible.
        logging.getLogger(__name__).warning("Automatic scoring failed", exc_info=True)


def dispatch(store, request: dict) -> dict:
    """Route the authenticated desktop's wing-scoped lifecycle operations."""
    op, key = request["op"], request.get("id")
    if op == "dashboard":
        return _dashboard(store)
    if op == "list_trash":
        return _list_trash(store)
    if op == "restore":
        return _restore(store, key)
    if op == "purge_trash":
        return _purge(store, key)
    if op == "history":
        return _history(store, key)
    if op == "revert":
        return _revert(store, key, request.get("version"))
    if op in ("evolution", "evolve", "undo_evolve"):
        from .library_evolution import evolve

        return evolve(store, request)
    _check(False, "无法识别的记忆管理请求。")
