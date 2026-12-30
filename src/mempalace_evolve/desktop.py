"""Local, line-delimited JSON worker for the desktop client. No listening socket."""

from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
from collections import Counter
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from mempalace_evolve.core.lifecycle import is_expired
from mempalace_evolve.core import authority as auth
from mempalace_evolve.sdk import EPISODIC, _ROOM_TYPE_MAP, MemPalace


class DesktopError(Exception):
    """A validation or storage problem that can be shown directly to the user."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tags(value) -> list[str]:
    # Older SDK versions allowed arbitrary scalar metadata under the tags key.
    if isinstance(value, (str, int, float)):
        value = [str(value)]
    if not isinstance(value, list) or not all(isinstance(t, str) for t in value):
        raise DesktopError("标签格式不正确，请用逗号分隔标签。")
    parts = (part.strip() for tag in value for part in tag.replace("，", ",").split(","))
    return list(dict.fromkeys(part for part in parts if part))


def _item(key: str, content: str, meta: dict, *, version=True) -> dict:
    created = str(meta.get("filed_at") or meta.get("added_at") or "")
    item = {
        "id": key,
        "content": content,
        "room": meta.get("room") or "general",
        "tags": _tags(meta.get("tags") or ""),
        "favorite": meta.get("favorite") is True,
        "status": meta.get("status", "active"),
        "source_type": auth.source(meta),
        "fact_scope": meta.get("fact_scope", ""),
        "verification": auth.state(meta),
        "share_policy": meta.get("share_policy", "inherit"),
        "created": created,
        "updated": str(meta.get("updated_at") or created),
    }
    if version:
        item["edit_version"] = _edit_version(item)
    return item


def _matches(item: dict, query: str) -> bool:
    # Include the localized names shown by the desktop for legacy categories.
    label = {"general": "常规", "playground": "交互记录"}.get(item["room"], "")
    haystack = "\n".join((item["content"], item["room"], label, *item["tags"])).casefold()
    return all(word in haystack for word in query.casefold().split())


def _edit_version(item: dict) -> str:
    """Only user-visible fields participate. A recall counter is not an edit."""
    fields = (
        "id",
        "content",
        "room",
        "tags",
        "favorite",
        "status",
        "updated",
        "verification",
        "share_policy",
    )
    data = json.dumps([item[name] for name in fields], ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


def _validate(content: str, room: str) -> None:
    if not isinstance(content, str) or not content.strip():
        raise DesktopError("请输入记忆内容。")
    if len(content) > 100_000:
        raise DesktopError("单条记忆不能超过 100000 个字符。")
    if not isinstance(room, str) or not room.strip():
        raise DesktopError("请输入分类名称。")


def _prepare(content: str, room: str, wing: str, meta: dict) -> dict:
    """Keep SDK fields, replacing only the identity and classification fields."""
    now = _now()
    meta.setdefault("filed_at", meta.get("added_at") or now)
    meta.setdefault("last_accessed", now)
    meta.setdefault("added_by", "desktop")
    meta.setdefault("source_file", "desktop")
    meta.setdefault("chunk_index", 0)
    meta.setdefault("recall_count", 0)
    meta.setdefault("cross_wing_hits", 0)
    meta.setdefault("memory_type", _ROOM_TYPE_MAP.get(room, EPISODIC))
    meta.update(
        wing=wing,
        room=room,
        content_hash=hashlib.md5(content.encode()).hexdigest()[:12],
    )
    return meta


def _json_path(request: dict) -> Path:
    path = Path(request.get("path") or "")
    if not path.is_absolute() or path.suffix.lower() != ".json":
        raise DesktopError("请选择 JSON 文件。")
    return path


class DesktopStore:
    """One worker owns a single local palace. Every read and mutation is wing-scoped."""

    def __init__(self, palace: MemPalace):
        self.palace = palace
        self.wing = palace.wing

    @property
    def collection(self):
        return self.palace._get_collection()

    def _records(self, key: str | None = None):
        data = self.collection.get(
            ids=[key] if key else None,
            where={"wing": self.wing},
            include=["documents", "metadatas"],
        )
        for doc_id, text, meta in zip(data["ids"], data["documents"], data["metadatas"]):
            if meta.get("wing") == self.wing and not is_expired(meta):
                yield doc_id, text, meta

    def _get(self, key: str):
        if isinstance(key, str) and key:
            record = next(self._records(key), None)
            if record and record[0] == key:
                return record
        raise DesktopError("找不到这条记忆，可能已删除或过期。请刷新后重试。")

    def _list(self, request: dict) -> dict:
        query = request.get("q", "").strip()
        room = request.get("room", "")
        offset = max(0, int(request.get("offset", 0)))
        limit = max(1, min(200, int(request.get("limit", 80))))
        records = list(self._records())
        metadata = {key: meta for key, _, meta in records}
        items = [_item(*record, version=False) for record in records]
        rooms = Counter(i["room"] for i in items)
        candidates = [
            i
            for i in items
            if (not room or i["room"] == room) and (not request.get("favorite") or i["favorite"])
        ]
        candidates.sort(key=lambda i: (i["updated"], i["id"]), reverse=True)
        evidence = {}
        mode = request.get("mode", "keyword")
        if query and candidates and mode in {"semantic", "hybrid", "bm25", "fusion", "deep"}:
            # The desktop intentionally never includes other wings' procedural notes.
            lookup = {item["id"]: item for item in candidates}
            rows = [{**item, "metadata": metadata[item["id"]]} for item in candidates]
            from mempalace_evolve.core.evidence import question

            if mode in {"hybrid", "deep"} and question(query).current:
                rows = [
                    row
                    for row in rows
                    if row["status"] not in {"superseded", "stale"}
                    and row["metadata"].get("stale") is not True
                ]
            rows = auth.scoped_candidates(rows, query)
            auth.annotate(rows)
            rows = [r for r in rows if r["review"] != "rejected"]
            flags = {r["id"]: r["review"] for r in rows}
            hits = self.palace.advanced_query.index.rank(
                self.collection, rows, query, mode=mode, limit=len(rows)
            )
            candidates = [lookup[hit["id"]] for hit in hits]
            evidence = {hit["id"]: dict(hit, review=flags[hit["id"]]) for hit in hits}
        elif query:
            candidates = [i for i in candidates if _matches(i, query)]
        visible = candidates[offset : offset + limit]
        for item in visible:
            item["edit_version"] = _edit_version(item)
        return {
            "items": visible,
            "evidence": {i["id"]: evidence[i["id"]] for i in visible if i["id"] in evidence},
            "deep_active": any("logit" in info for info in evidence.values()),
            "pair_count": max((info.get("pair_count", 0) for info in evidence.values()), default=0),
            "total": len(candidates),
            "count": len(items),
            "favorites": sum(i["favorite"] for i in items),
            "rooms": [{"name": name, "count": rooms[name]} for name in sorted(rooms)],
            "path": str(self.palace.path),
            "wing": self.wing,
        }

    def _save(self, request: dict) -> dict:
        key = request.get("id")
        text = request.get("content")
        room = request.get("room", "general")
        _validate(text, room)
        room = room.strip()
        before = self._get(key) if key else None
        if before and before[2].get("status") == "superseded":
            raise DesktopError("该版本已被替代。请在“版本与反馈”中选择恢复为新版本。")
        if before and "expected_content" in request and request["expected_content"] != before[1]:
            raise DesktopError("记忆已经改变，请刷新后再编辑。")
        if (
            before
            and "expected_version" in request
            and request["expected_version"] != _item(*before)["edit_version"]
        ):
            raise DesktopError("另一客户端已更新这条记忆。请先复制草稿，再刷新并合并修改。")
        meta = before[2] if before else {}
        from .library import _unique

        _unique(self, text, room, key or None)
        if "favorite" in request and not isinstance(request["favorite"], bool):
            raise DesktopError("收藏状态无效。")
        if "tags" in request:
            meta["tags"] = ",".join(_tags(request["tags"]))
        if "favorite" in request:
            meta["favorite"] = request["favorite"]
        if meta.get("room") != room:
            meta["memory_type"] = _ROOM_TYPE_MAP.get(room, EPISODIC)
        _prepare(text, room, self.wing, meta)
        meta["updated_at"] = _now()
        if before and before[1] != text:
            auth.correct_metadata(meta)
            meta["change_reason"] = "更正"
        if not before:
            meta.update(
                source_type="user",
                verification="confirmed",
                user_confirmed=True,
                last_verified_at=meta["updated_at"],
                valid_from=meta["updated_at"],
            )
        if key:
            from mempalace_evolve.library import editing

            with editing(self, key, text, meta):
                if before[1] != text:
                    from .review import remove_derived

                    remove_derived(self.palace, [key])
                self.collection.update(ids=[key], documents=[text], metadatas=[meta])
            self.palace.advanced_query.index.invalidate([key])
        else:
            # Stable IDs allow edits followed by re-adding the original text.
            key = f"drawer_desktop_{uuid4().hex}"
            self.collection.add(ids=[key], documents=[text], metadatas=[meta])
            if room in auth.FACT_ROOMS:
                self.palace._handle_contradiction(self.collection, key, text, room, meta)
        return {"item": _item(*self._get(key))}

    def _export(self, path: Path) -> dict:
        data = self.palace.export()
        data["memories"] = [m for m in data["memories"] if not is_expired(m["metadata"])]
        data["count"] = len(data["memories"])
        # Replace the selected file only after serialization succeeds.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
            temporary = Path(temp.name)
        try:
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return {"count": data["count"]}

    def _import(self, path: Path) -> dict:
        try:
            records = json.loads(path.read_text(encoding="utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DesktopError("文件内容无效，请选择 UTF-8 编码的 JSON 备份。") from exc
        if isinstance(records, dict):
            records = records.get("memories")
        if not isinstance(records, list):
            raise DesktopError("没有找到记忆列表，请选择 MemPalace 导出的 JSON 文件。")
        seen = {(meta.get("room"), text) for _, text, meta in self._records()}
        pending = []
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("metadata", {}), dict):
                raise DesktopError("备份包含无效记录，未导入任何内容。")
            meta = dict(record.get("metadata", {}))
            text = record.get("content")
            room = record.get("room", meta.get("room", "general"))
            _validate(text, room)
            room = room.strip()
            if is_expired(meta) or (room, text) in seen:
                continue
            seen.add((room, text))
            meta["tags"] = ",".join(_tags(record.get("tags", meta.get("tags", ""))))
            meta["favorite"] = record.get("favorite", meta.get("favorite")) is True
            meta.setdefault("source_file", record.get("source_file") or "desktop")
            if not all(isinstance(v, (str, bool, int, float)) for v in meta.values()):
                raise DesktopError("备份中的元数据格式无效，未导入任何内容。")
            pending.append((text, _prepare(text, room, self.wing, meta)))

        # Validate the full input before starting a write. Re-importing after
        # a storage failure skips any batches already completed.
        for start in range(0, len(pending), 64):
            batch = pending[start : start + 64]
            self.collection.add(
                ids=[f"drawer_desktop_{uuid4().hex}" for _ in batch],
                documents=[text for text, _ in batch],
                metadatas=[meta for _, meta in batch],
            )
        return {"count": len(pending), "skipped": len(records) - len(pending)}

    def dispatch(self, request: dict) -> dict:
        """Execute one request. Validation failures are handled by the pipe boundary."""
        from mempalace_evolve import library

        from . import project_ui

        op = request.get("op")
        if op in project_ui.COMMANDS:
            return project_ui.dispatch(self, request)
        if op == "clear_vector_cache":
            try:
                removed = self.palace.advanced_query.index.clear_cache(strict=True)
            except ValueError as exc:
                raise DesktopError(str(exc)) from exc
            return {
                "message": f"已清理 {removed} 个磁盘向量，同时释放内存索引。下次语义检索会重新计算。"
            }
        if op == "list":
            library.auto_evolve(self)
            result = self._list(request)
            if request.get("q", "").strip() and request.get("track"):
                library.record_activity(self, "搜索记忆", f"{result['total']} 条结果")
            return result
        if op == "locate":
            key = request.get("id")
            self._get(key)
            ordered = sorted(
                (_item(*r) for r in self._records()),
                key=lambda row: (row["updated"], row["id"]),
                reverse=True,
            )
            return {"index": next(i for i, row in enumerate(ordered) if row["id"] == key)}
        if op == "save":
            result = self._save(request)
            library.record_activity(self, "编辑记忆" if request.get("id") else "新建记忆", "")
            return result
        if op in {
            "list_trash",
            "restore",
            "purge_trash",
            "history",
            "revert",
            "dashboard",
            "evolution",
            "evolve",
            "undo_evolve",
        }:
            return library.dispatch(self, request)
        if op in {"graph", "graph_save", "graph_delete"}:
            from mempalace_evolve import graph_view

            return graph_view.dispatch(self, request)
        if op == "import_documents":
            from mempalace_evolve import document_import

            result = document_import.dispatch(self, request)
            library.record_activity(self, "导入文档", f"{result['count']} 条记忆")
            return result
        if op in ("favorite", "delete"):
            key, text, meta = self._get(request.get("id"))
            if op == "delete":
                return library.trash(self, key)
            if not isinstance(request.get("favorite"), bool):
                raise DesktopError("收藏状态无效。")
            meta["favorite"] = request["favorite"]
            self.collection.update(ids=[key], metadatas=[{"favorite": meta["favorite"]}])
            library.record_activity(self, "收藏记忆" if meta["favorite"] else "取消收藏", "")
            return {"item": _item(key, text, meta)}
        if op in ("export", "import"):
            handler = self._export if op == "export" else self._import
            result = handler(_json_path(request))
            library.record_activity(
                self, "导出记忆" if op == "export" else "导入记忆", f"{result['count']} 条记忆"
            )
            return result
        if op == "health":
            from mempalace_evolve.doctor import run_doctor

            with redirect_stdout(io.StringIO()):
                if not run_doctor():
                    raise DesktopError("自检未通过。请检查模型、运行库和存储目录。")
            from mempalace_evolve.core.zh_encoder import get_encoder
            from mempalace_evolve.core.cross_encoder import get_reranker

            encoder = get_encoder()
            reranker = get_reranker()
            if reranker is not None:
                reranker.score("中文检索", ["检查本地模型"])
            if encoder is not None:
                vector = encoder.encode(["本地中文检索"], query=True)
                if vector.shape != (1, 512):
                    raise DesktopError("中文向量模型自检失败。")
            return {
                "message": "本机环境、记忆读写和知识图谱检查全部通过。"
                + (
                    "中文 BGE 检索已就绪。"
                    if encoder is not None
                    else "未加载中文模型，使用原有向量和 BM25。"
                )
                + ("深度重排已就绪。" if reranker else "深度模型未加载，使用轻量重排。"),
                "chinese_encoder": encoder.name if encoder is not None else None,
                "reranker": reranker.name if reranker else None,
            }
        raise DesktopError("无法识别的操作。")


def main() -> None:
    """Read one UTF-8 JSON object per line and return exactly one response per request."""
    output = sys.stdout
    sys.stdin.reconfigure(encoding="utf-8-sig")
    output.reconfigure(encoding="utf-8")
    from mempalace_evolve.desktop import DesktopError as WorkerError
    from mempalace_evolve.local_service import DesktopClient

    client = None
    with redirect_stdout(sys.stderr):
        try:
            for line in sys.stdin:
                try:
                    request = json.loads(line)
                    if not isinstance(request, dict):
                        raise DesktopError("请求格式不正确。")
                    if request.get("op") == "quit":
                        print('{"ok":true}', file=output, flush=True)
                        break
                    if str(request.get("op", "")).startswith("client_"):
                        from mempalace_evolve import client_setup

                        result = client_setup.dispatch(None, request)
                    else:
                        if client is None:
                            client = DesktopClient()
                            if client.wing == "global":
                                from mempalace_evolve.workspace import selected

                                client.wing = selected(client.path)
                                os.environ["MEMPALACE_WING"] = client.wing
                        result = client.dispatch(request)
                        if request.get("op") in {"project_create", "project_switch"}:
                            client.wing = result["wing"]
                            os.environ["MEMPALACE_WING"] = client.wing
                    response = {"ok": True, **result}
                except (DesktopError, WorkerError) as exc:
                    response = {"ok": False, "error": str(exc)}
                except json.JSONDecodeError:
                    response = {"ok": False, "error": "请求格式不正确。"}
                except OSError:
                    response = {"ok": False, "error": "无法读写文件，请检查文件位置和权限。"}
                except Exception:
                    response = {"ok": False, "error": "操作失败，请检查数据目录或运行本机自检。"}
                print(json.dumps(response, ensure_ascii=False), file=output, flush=True)
        finally:
            if client is not None:
                client.close()


if __name__ == "__main__":
    main()
