"""Select prompt evidence independently of browse ranking. Read-only preview by default."""

from __future__ import annotations

import re

from .core import authority as auth
from .core.evidence import historical
from .core.retrieval import excerpt
from .exceptions import ValidationError
from .workspace import record_use, resume

_HINT = "[相关线索，不能据此确认答案] "
_DIRECT = re.compile(r"哪|什么|为何|为啥|谁|怎么|如何|多少|是否|能否|几|何时|[？?]")


def _format_hit(hit, related):
    m = hit["metadata"]
    e = hit["explanation"]["retrieval"]
    trust = hit["explanation"]["authority"]
    body = hit["content"]
    part = excerpt(body, e)
    if span := e.get("passage"):
        part = ("…" if span[0] else "") + part + ("…" if span[1] < len(body) else "")
    elif len(part) > 500:
        part = part[:499] + "…"
    state = trust["status"]
    label = f"[{state}] " if state in ("superseded", "stale") else ""
    if m.get("fact_scope"):
        label += f"[适用条件 · {m['fact_scope']}] "
    if related:
        label += _HINT
    elif state == "confirmed":
        label += "[已确认] "
    return {
        "id": hit["drawer_id"],
        "kind": "hint" if related else "memory",
        "source_type": trust["source_type"],
        "status": state,
        "line": f"- [{m.get('room') or 'general'}] {label}{part}",
    }


def _previous(palace, hit, query, already):
    """Resolve a previous edition even when the text was edited in place."""
    key = hit["drawer_id"]
    meta = hit["metadata"]
    if key in already:
        return False
    if not (meta.get("versioned") or meta.get("superseded_by_id") or meta.get("correction_count")):
        return None
    history = palace.version_history(key)["items"]
    prior = [
        r
        for r in history
        if r["to"] and r["verification"] not in {"expired", "rejected", "pending"}
    ]
    if not prior:
        return None
    already.update(r["id"] for r in history)
    record = prior[-1] if re.search(r"最初|一开始|起初|original", query, re.I) else prior[0]
    stamp = record["to"][:10]
    text = record["content"]
    if len(text) > 500:
        text = text[:499] + "…"
    return {
        "id": record["id"],
        "kind": "history",
        "version_id": record["version_id"],
        "source_type": record["source_type"],
        "status": "superseded",
        "line": f"- [{hit['room']}] [superseded] [历史版本，至 {stamp}] {text}",
    }


def plan(palace, query, *, limit=10, max_tokens=2000, track=False):
    if not isinstance(query, str):
        raise ValidationError("Context query must be text")
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValidationError("Context limit must be between 1 and 100")
    if type(max_tokens) is not int or max_tokens < 0:
        raise ValidationError("Invalid context budget")
    result = {
        "wing": palace.wing,
        "items": [],
        "text": "",
        "conflicts": 0,
        "pending": 0,
        "mode": "search",
    }
    if not query.strip() or not max_tokens:
        return result
    if auth.RESUME.fullmatch(query.strip()):
        card = resume(palace, budget=min(max_tokens, 50000), track=track)
        return {**result, "text": card["text"], "mode": "resume", "conflicts": card["conflicts"]}
    past = historical(query)
    hits = palace.advanced_query.rank(
        query,
        mode="hybrid",
        limit=max(12, limit),
        threshold=0.8,
        shared=False,
        active_only=not past,
    )
    candidates = []
    disputes = set()
    direct = bool(_DIRECT.search(query))
    # Only widen the evidence window when a real match exists. An unrelated
    # library must never produce five near-random "possible answers".
    has_match = any(
        hit["explanation"]["retrieval"].get("context_reason") == "matched"
        and hit["explanation"]["authority"]["status"] not in auth.BLOCKED
        for hit in hits[:3]
    )
    for position, hit in enumerate(hits):
        exp = hit["explanation"]
        evidence = exp["retrieval"]
        reason = evidence["context_reason"]
        trust = exp["authority"]
        state = trust["status"]
        features = evidence.get("features", {})
        cosine = features.get("cosine", 0)
        hint = (
            reason == "topic_only"
            and position < 2
            and evidence.get("model", "").startswith("bge-")
            and cosine >= (0.70 if features.get("answer_form") else 0.60)
        )
        if (
            direct
            and has_match
            and position < 5
            and not features.get("has_identifier")
            and evidence.get("model", "").startswith("bge-")
            and not features.get("answer_form")
            and not features.get("scope", 0) < 0
        ):
            if reason == "topic_only" and cosine >= 0.56:
                hint = True
            elif reason == "weak_match" and cosine >= 0.52 and features.get("term_match"):
                hint = True
        if state in ("rejected", "expired", "disputed"):
            continue
        if state in ("conflict", "pending"):
            if reason == "matched" or hint:
                if state == "conflict":
                    disputes.add(trust["conflict_id"])
                else:
                    result["pending"] += 1
            continue
        if state in ("superseded", "stale") and not past:
            continue
        if reason != "matched" and not hint:
            continue
        candidates.append((hit, hint))
    result["conflicts"] = len(disputes)
    lines = []
    space = max_tokens
    if disputes:
        warning = f"【待确认】有 {len(disputes)} 组相互冲突的记忆，未指定生效版本，请先核对。"
        if len(warning) <= space:
            lines.append(warning)
            space -= len(warning)
    # Similar entries are not independent corroboration. For a direct question
    # surface competing claims as leads instead of two simultaneous facts.
    ranked = []
    seen_chains = set()
    for i, (hit, hint) in enumerate(candidates):
        if past:
            earlier = _previous(palace, hit, query, seen_chains)
            if earlier is not None:
                if earlier:
                    ranked.append(earlier)
                continue
        exp = hit["explanation"]
        ev = exp["retrieval"]
        f = ev.get("features", {})
        trusted = exp["authority"]["status"] == "confirmed"
        specific = bool(f.get("phrase") or f.get("identifier_match") == 1)
        if (
            i >= 5
            and not (trusted or specific)
            and hit["_score"] < candidates[0][0]["_score"] * 0.52
        ):
            continue
        ambiguous = False
        if direct and not trusted and not specific:
            ambiguous = any(
                other["room"] == hit["room"]
                and other["id"] != hit["id"]
                and other["content"] != hit["content"]
                and (
                    other["_score"] >= hit["_score"] * 0.60
                    or (other["explanation"]["retrieval"].get("cosine") or 0)
                    >= max(0.55, (ev.get("cosine") or 0) - 0.18)
                )
                for other, _ in candidates[:3]
            )
        item = _format_hit(hit, hint or ambiguous)
        ranked.append(item)
    seen = set()
    for item in ranked:
        if item["line"] in seen:
            continue
        cost = len(item["line"]) + bool(lines)
        if cost > space:
            continue
        lines.append(item["line"])
        seen.add(item["line"])
        result["items"].append(item)
        space -= cost
        if len(result["items"]) >= limit:
            break
    if track:
        record_use(palace, [item["id"] for item in result["items"]], injection=True)
    result["text"] = "\n".join(lines)
    return result
