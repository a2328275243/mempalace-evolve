"""Read the existing knowledge graph and optionally overlay local category/tag links."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from uuid import uuid4

from mempalace_evolve.desktop import DesktopError, _item


def _change(store, req):
    graph = store.palace._get_kg()
    key = req.get("id")
    deleting = req["op"] == "graph_delete"
    if deleting and not key:
        raise DesktopError("请选择需要移除的关系。")
    if not deleting:
        values = [req.get(field) for field in ("subject", "predicate", "object")]
        if any(not isinstance(v, str) or not 1 <= len(v.strip()) <= 150 for v in values):
            raise DesktopError("请填写两个实体和关系，每项限 150 字。")
        subject, predicate, obj = (v.strip() for v in values)
        sid, oid = graph._entity_id(subject), graph._entity_id(obj)
        if not sid or not oid or sid == oid:
            raise DesktopError("请填写两个不同的有效实体。")
        pred = predicate.lower().replace(" ", "_")

    # Version changes atomically. Retain the old triple for timeline queries.
    now = datetime.now(timezone.utc).isoformat()
    with graph._get_conn() as conn:
        if key:
            old = conn.execute(
                "SELECT subject,predicate,object FROM triples WHERE id=? AND valid_to IS NULL",
                (key,),
            ).fetchone()
            if not old:
                raise DesktopError("关系已变更，请刷新后重试。")
            if not deleting and old == (sid, pred, oid):
                return {"message": "关系没有变化。", "focus": subject}
            conn.execute("UPDATE triples SET valid_to=? WHERE id=?", (now, key))
        if not deleting:
            if conn.execute(
                "SELECT 1 FROM triples WHERE subject=? AND predicate=? AND object=? "
                "AND valid_to IS NULL",
                (sid, pred, oid),
            ).fetchone():
                raise DesktopError("图谱中已有相同关系。")
            conn.executemany(
                "INSERT OR IGNORE INTO entities(id,name) VALUES(?,?)", [(sid, subject), (oid, obj)]
            )
            conn.execute(
                "INSERT INTO triples(id,subject,predicate,object,valid_from,source_file) "
                "VALUES(?,?,?,?,?,?)",
                ("desktop_" + uuid4().hex, sid, pred, oid, now, "desktop"),
            )
    graph._query_cache.invalidate()
    return {
        "message": "已移除关系。" if deleting else "已保存关系。",
        "focus": "" if deleting else subject,
    }


def dispatch(store, request: dict) -> dict:
    """Query a neighborhood. Each response is bounded, and every hub can be paged."""
    if request["op"] in {"graph_save", "graph_delete"}:
        return _change(store, request)
    query = str(request.get("q") or "").strip().casefold()
    center = str(request.get("focus") or "")
    graph = store.palace._get_kg()
    with graph._get_conn() as conn:
        data = conn.execute(
            "SELECT t.id, a.name,t.predicate,b.name FROM triples t "
            "JOIN entities a ON a.id=t.subject JOIN entities b ON b.id=t.object "
            "WHERE t.valid_to IS NULL ORDER BY t.extracted_at DESC,t.rowid DESC"
        ).fetchall()
    active = len(data)
    records = [_item(*r) for r in store._records()]
    if request.get("tags", True):
        pairs = set()
        for item in records:
            room = {"general": "常规", "playground": "交互记录"}.get(item["room"], item["room"])
            for tag in item["tags"]:
                if room != tag:
                    pairs.add((room, tag))
        data.extend(("", a, "标签", b) for a, b in sorted(pairs))
    degrees = Counter(n for _, a, _, b in data for n in (a, b))
    names = [name for name, _ in degrees.most_common()]
    hits = [n for n in names if query in n.casefold()]
    if query and not hits:
        hits = list(dict.fromkeys(a for _, a, p, _ in data if query in p.casefold()))
    if center not in degrees:
        center = next((n for n in hits if n.casefold() == query), next(iter(hits), ""))
    links = [r for r in data if center and center in (r[1], r[3])]
    page = min(max(int(request.get("page", 0)), 0), max(0, (len(links) - 1) // 10))
    edges = [
        {"id": key, "subject": a, "predicate": p, "object": b, "other": b if a == center else a}
        for key, a, p, b in links[page * 10 : page * 10 + 10]
    ]
    related = []
    if center:
        for item in records:
            room = {"general": "常规", "playground": "交互记录"}.get(item["room"], item["room"])
            if center.casefold() in "\n".join([item["content"], room, *item["tags"]]).casefold():
                related.append({"id": item["id"], "content": item["content"][:140]})
                if len(related) >= 12:
                    break
    return {
        "focus": center,
        "entities": len(names),
        "facts": active,
        "tag_edges": len(data) - active,
        "degree": len(links),
        "page": page,
        "edges": edges,
        "matches": hits[:100],
        "related": related,
    }
