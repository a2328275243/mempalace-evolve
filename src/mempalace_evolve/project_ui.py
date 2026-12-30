"""Commands for the local desktop only. Remote tools cannot switch project or move notes."""

from __future__ import annotations

from . import workspace, review
from .core import authority as auth
from .exceptions import ValidationError

COMMANDS = {
    "projects",
    "project_create",
    "project_switch",
    "project_policy",
    "project_move",
    "project_share",
    "note_scope",
    "checkpoint",
    "resume",
    "preview_context",
    "memory_info",
    "version_chain",
    "restore_version",
    "review_queue",
    "feedback",
    "resolve_conflict",
}
MUTATIONS = COMMANDS - {
    "projects",
    "resume",
    "preview_context",
    "memory_info",
    "version_chain",
    "review_queue",
}


def dispatch(store, req):
    from .desktop import DesktopError
    from .sdk import _REVISION_LOCK

    with _REVISION_LOCK:
        try:
            return _dispatch(store.palace, req)
        except ValidationError as exc:
            raise DesktopError(str(exc)) from exc


def _dispatch(p, req):
    op = req["op"]
    key = req.get("id")
    expected = req.get("expected_revision")
    if op == "projects":
        return {
            "items": workspace.projects(p),
            "wing": p.wing,
            "strict": p.wing in workspace.strict_wings(p.path),
        }
    if op in {"project_switch", "project_create"}:
        create = op == "project_create"
        return workspace.configure(
            p,
            req.get("target"),
            strict=req.get("strict", True) if create else None,
            create=create,
            select=True,
        )
    if op == "project_policy":
        if type(req.get("strict")) is not bool:
            raise ValidationError("请指定隔离策略。")
        return {**p.configure_project(strict=req["strict"]), "message": "已保存项目隔离设置。"}
    if op == "resume":
        return workspace.resume(p, budget=req.get("max_tokens", 3000), edit=True)
    if op == "checkpoint":
        return p.save_checkpoint(req.get("fields"), expected_revision=expected)
    if op == "preview_context":
        return p.preview_context(
            req.get("query"), limit=req.get("limit", 5), max_tokens=req.get("max_tokens", 2000)
        )
    if op == "memory_info":
        return p.memory_info(key)
    if op == "version_chain":
        info = p.memory_info(key)
        return {
            **p.version_history(key),
            "info": info,
            "projects": workspace.projects(p),
            "source_label": auth.SOURCES[info["source_type"]],
        }
    if op == "review_queue":
        return p.review_queue()
    if op == "resolve_conflict":
        result = p.resolve_conflict(req.get("conflict_id"), key)
    elif op == "restore_version":
        result = p.restore_version(key, req.get("version_id"), expected_revision=expected)
    elif op == "note_scope":
        result = review.set_scope(p, key, req.get("fact_key"), req.get("fact_scope"), expected)
    elif op == "project_move":
        result = review.move(p, key, req.get("target"), expected)
    elif op == "project_share":
        result = review.share(p, key, req.get("policy"), expected)
    elif op == "feedback":
        result = p.feedback(key, req.get("action"), expected_revision=expected)
    else:
        raise ValidationError("未知项目操作。")
    if not result["updated"]:
        raise ValidationError("记录已经变化，请刷新后重新核对。")
    return {**result, "message": "已更新。"}
