"""Project policy and structured handoffs in the library's existing SQLite sidecar."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import Counter
from contextlib import closing
from uuid import uuid4

from .core import authority as auth
from .core.lifecycle import is_expired
from .exceptions import StorageError, ValidationError
from .library import _db, _event

LOG = logging.getLogger(__name__)
FIELDS = {
    "goal": "项目目标",
    "progress": "当前进度",
    "completed": "已完成",
    "decisions": "有效决定",
    "constraints": "约束与偏好",
    "blockers": "待解决",
    "next_steps": "下一步",
    "verification": "最近验证",
}
ROOMS = {
    "goal": "goal",
    "goals": "goal",
    "目标": "goal",
    "项目目标": "goal",
    "progress": "progress",
    "进度": "progress",
    "当前进度": "progress",
    "completed": "completed",
    "已完成": "completed",
    "decisions": "decisions",
    "architecture": "decisions",
    "config": "decisions",
    "决策": "decisions",
    "决定": "decisions",
    "配置": "decisions",
    "constraints": "constraints",
    "preferences": "constraints",
    "约束": "constraints",
    "偏好": "constraints",
    "blockers": "blockers",
    "待解决": "blockers",
    "阻塞": "blockers",
    "next_steps": "next_steps",
    "next": "next_steps",
    "下一步": "next_steps",
    "待办": "next_steps",
    "verification": "verification",
    "tests": "verification",
    "验证": "verification",
    "测试": "verification",
}


def store_for(palace):
    from .desktop import DesktopStore

    return DesktopStore(palace)


def name(value):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value.strip()) > 80
        or re.search(r"[\x00-\x1f\x7f]", value)
    ):
        raise ValidationError("项目名需为 1 到 80 个可见字符。")
    return value.strip()


def strict_wings(root):
    """Existing libraries without a project table retain their legacy shared graph."""
    path = root / "library.sqlite3"
    if not path.exists():
        return set()
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='projects'"
            ).fetchone():
                return set()
            return {row[0] for row in db.execute("SELECT wing FROM projects WHERE strict=1")}
    except sqlite3.Error as exc:
        raise StorageError("无法读取分组隔离策略，已停止跨项目访问。") from exc


def graph_path(palace):
    if palace.wing in strict_wings(palace.path):
        return palace.path / ("project-graph-" + auth.digest(palace.wing) + ".sqlite3")
    return palace.path / "knowledge_graph.sqlite3"


def selected(root):
    path = root / "library.sqlite3"
    if path.exists():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='desktop_selection'"
            ).fetchone():
                row = db.execute("SELECT wing FROM desktop_selection WHERE slot=1").fetchone()
                if row:
                    return row[0]
    return "global"


def projects(palace):
    rows = palace._get_collection().get(include=["metadatas"])
    counts = Counter(
        m.get("wing") for m in rows["metadatas"] if m and m.get("wing") and not is_expired(m)
    )
    with _db(store_for(palace)) as db:
        names = {
            r["wing"]
            for r in db.execute(
                "SELECT wing FROM projects UNION SELECT wing FROM checkpoints UNION SELECT wing FROM trash"
            )
        }
    names.update(counts)
    names.update(["global", palace.wing])
    private = strict_wings(palace.path)
    return [
        {"wing": w, "count": counts[w], "strict": w in private}
        for w in sorted(names, key=lambda w: (w != "global", w.casefold()))
    ]


def configure(palace, wing, *, strict=None, create=False, select=False):
    wing = name(wing)
    if strict is not None and type(strict) is not bool:
        raise ValidationError("隔离设置无效。")
    if create and any(p["wing"] == wing for p in projects(palace)):
        raise ValidationError("已存在同名项目。")
    if select and not create and not any(p["wing"] == wing for p in projects(palace)):
        raise ValidationError("找不到项目，请刷新列表。")
    with _db(store_for(palace)) as db:
        db.execute(
            "INSERT OR IGNORE INTO projects VALUES(?,?,?)", (wing, int(strict or False), auth.now())
        )
        if strict is not None:
            db.execute("UPDATE projects SET strict=? WHERE wing=?", (int(strict), wing))
        if select:
            db.execute("INSERT OR REPLACE INTO desktop_selection VALUES(1,?)", (wing,))
        _event(db, wing, "创建项目" if create else "切换项目" if select else "更新隔离策略")
    if palace._kg is not None:
        palace._kg.close()
        palace._kg = None
    if palace._advanced_query is not None:
        palace.advanced_query.index.invalidate()
    return {"wing": wing, "strict": wing in strict_wings(palace.path)}


def record_use(palace, ids, *, injection=False):
    """Track exposure separately from usefulness. Do not store queries or note text."""
    if not ids:
        return
    try:
        with _db(store_for(palace)) as db:
            db.executemany(
                """INSERT INTO usage_counts (wing,key,retrievals,injections) VALUES (?,?,?,?)
                ON CONFLICT(wing,key) DO UPDATE SET retrievals=retrievals+excluded.retrievals,
                injections=injections+excluded.injections""",
                [(palace.wing, key, int(not injection), int(injection)) for key in set(ids)],
            )
    except (OSError, sqlite3.Error) as exc:
        LOG.warning("Usage counters unavailable (%s)", type(exc).__name__)


def usage(palace, key):
    with _db(store_for(palace)) as db:
        row = db.execute(
            "SELECT retrievals,injections FROM usage_counts WHERE wing=? AND key=?",
            (palace.wing, key),
        ).fetchone()
    return {"retrieval_count": row[0] if row else 0, "injection_count": row[1] if row else 0}


def checkpoint(palace, fields, *, expected_revision=None, origin="user"):
    """Write a complete, explicit handoff. Blank fields fall back to live notes."""
    if (
        not isinstance(fields, dict)
        or set(fields) - FIELDS.keys()
        or origin not in ("user", "client")
    ):
        raise ValidationError("交接卡字段或来源无效。")
    cleaned = {}
    for key, value in fields.items():
        if not isinstance(value, str) or len(value) > 4000 or "\x00" in value:
            raise ValidationError("每栏请填写不超过 4000 字的文本。")
        if value.strip():
            cleaned[key] = value.strip()
    updated = auth.now()
    revision = uuid4().hex
    with _db(store_for(palace)) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT revision FROM checkpoints WHERE wing=?", (palace.wing,)).fetchone()
        current = row[0] if row else ""
        if (expected_revision or "") != current:
            return {
                "updated": False,
                "reason": "changed",
                "revision": current,
                "message": "交接卡已更新，请重新读取并合并草稿。",
            }
        db.execute(
            "INSERT OR REPLACE INTO checkpoints VALUES(?,?,?,?,?)",
            (palace.wing, revision, updated, json.dumps(cleaned, ensure_ascii=False), origin),
        )
        _event(db, palace.wing, "保存项目交接卡" if cleaned else "清空项目交接卡")
    return {
        "updated": True,
        "revision": revision,
        "saved_at": updated,
        "message": "已保存项目交接卡。",
    }


def resume(palace, *, budget=3000, track=False, edit=False):
    """Build the handoff from current facts. Do not infer that a task is done."""
    from .review import records

    if type(budget) is not int or not 0 <= budget <= 50000:
        raise ValidationError("无效的上下文长度。")
    with _db(store_for(palace)) as db:
        row = db.execute("SELECT * FROM checkpoints WHERE wing=?", (palace.wing,)).fetchone()
    saved = json.loads(row["fields"]) if row else {}
    rows = records(palace)
    conflicts = auth.annotate(rows)
    rows.sort(
        key=lambda r: (
            r["metadata"].get("updated_at") or r["metadata"].get("filed_at") or "",
            r["id"],
        ),
        reverse=True,
    )
    groups = {k: [] for k in FIELDS}
    for item in rows:
        m = item["metadata"]
        field = ROOMS.get(str(m.get("room", "")).casefold())
        if not field or item["review"] in auth.BLOCKED:
            continue
        if (
            field in ("verification", "completed")
            and item["review"] != "confirmed"
            and auth.source(m) not in ("user", "user_edit", "test_run")
        ):
            continue
        limit = 1 if field in ("goal", "progress", "verification") else 5
        if len(groups[field]) < limit:
            groups[field].append(item)
    lines = []
    used = []
    fields = {}

    def append(line):
        remaining = budget - sum(len(x) + 1 for x in lines)
        if remaining <= 0:
            return False
        if len(line) > remaining:
            return False
        lines.append(line)
        return True

    unresolved = sum(not p["resolved_by_trust"] for p in conflicts)
    if saved or any(groups.values()) or unresolved:
        append("项目 · " + palace.wing)
    if unresolved:
        append(f"待确认 · {unresolved} 组事实冲突，已排除未决值。")
    if saved:
        append(
            ("交接卡 · 用户记录 " if row["origin"] == "user" else "交接卡 · 客户端记录，需核对 ")
            + row["saved_at"][:10]
        )
    contested = {
        ROOMS.get(str(p["room"]).casefold()) for p in conflicts if not p["resolved_by_trust"]
    }
    visible_saved = {}
    # Mask exact withdrawals and superseded values without copying retired
    # material into the automatic handoff's structured fields.
    withdrawn = {
        r["content"].strip()
        for r in rows
        if r["review"] in {"rejected", "disputed", "superseded", "pending"}
    }
    withdrawn.difference_update(
        r["content"].strip() for r in rows if r["review"] in {"confirmed", "recorded"}
    )
    for key, label in FIELDS.items():
        # A saved handoff is a snapshot. Newer live facts take priority and
        # an unresolved dispute must not sneak back through a stale card.
        recent = (
            groups[key]
            and row
            and str(
                groups[key][0]["metadata"].get("updated_at")
                or groups[key][0]["metadata"].get("filed_at", "")
            )
            > row["saved_at"]
        )
        if (
            key in saved
            and key not in contested
            and not recent
            and not any(line.strip() in withdrawn for line in saved[key].splitlines())
        ):
            visible_saved[key] = fields[key] = saved[key]
            append(f"【{label}】{saved[key]}")
            continue
        if not groups[key]:
            continue
        pieces = []
        for item in groups[key]:
            text = item["content"]
            if len(text) > 380:
                text = text[:379] + "…"
            if item["metadata"].get("fact_scope"):
                text = f"[{item['metadata']['fact_scope']}] {text}"
            pieces.append(text)
            if append(f"【{label}】{text}"):
                used.append(item["id"])
        fields[key] = "\n".join(pieces)
    if track:
        record_use(palace, used, injection=True)
    return {
        "wing": palace.wing,
        "revision": row["revision"] if row else "",
        "saved_at": row["saved_at"] if row else "",
        "origin": row["origin"] if row else "",
        "manual": saved if edit else visible_saved,
        "outdated_fields": sorted(set(saved) - set(visible_saved)),
        "fields": fields,
        "conflicts": unresolved,
        "text": "\n".join(lines),
        "record_ids": used,
        "strict": palace.wing in strict_wings(palace.path),
    }
