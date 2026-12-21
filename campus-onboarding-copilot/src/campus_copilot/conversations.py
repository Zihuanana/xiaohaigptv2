# -*- coding: utf-8 -*-
"""对话管理（2026-12-18 v2 dev20）：持久化会话与「对话列表」，网页端 + 插件端共用。

背景：SessionStore 只有内存（重启即丢、max_turns=8）、网页端只靠 localStorage，
无法「开新对话 / 长程对话 / 和插件端对话列表打通」。这里新增一份持久化会话记录：

    data/conversations.json
    {
      "v": 1,
      "items": {
        "<session_id>": {
          "id": "<session_id>",
          "title": "LLM 生成的标题（没有就用第一句提问）",
          "created_at": "2026-12-18T12:00:00",
          "updated_at": "2026-12-18T12:01:00",
          "page": {"url": "...", "title": "...", "favicon": "..."} | null,
          "turns": 3,
          "preview": "第一条用户问题…",
          "messages": [
            {"role": "user", "content": "...", "time": 1766...},
            {"role": "assistant", "content": "...", "time": 1766..., "meta": {...}}
          ]
        }
      }
    }

约定：
- 列表项给前端：id / title / updated_at / created_at / turns / page(url,title,favicon) / preview。
- 消息给前端恢复：role / content / time / meta（AI 的 answer_status、citations 等，便于还原引用）。
- 全部读写加锁 + 原子写（先写 .tmp 再 replace）；任何异常都不应阻断问答。
- 列表按 updated_at 倒序，最多保留 200 条会话（超出的最旧会被裁掉）。
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .config import DATA_DIR

CONV_PATH = Path(DATA_DIR) / "conversations.json"
_LOCK = threading.RLock()
_MAX_CONVERSATIONS = 200
_MAX_MESSAGES = 120  # 60 轮
_META_FIELDS = (
    "answer_status", "confidence", "source", "refusal_kind", "uncertain", "suggestions",
    "citations", "citation_metadata", "search_results", "search_tier_used", "actions",
    "navigation",
)


def _now_iso() -> str:
    # 微秒精度：同一秒内连续两条会话也能按 updated_at 正确排序
    return datetime.now().isoformat(timespec="microseconds")


def _load() -> Dict[str, object]:
    try:
        raw = json.loads(CONV_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), dict):
            return raw
    except (OSError, ValueError):
        pass
    return {"v": 1, "items": {}}


def _save(data: Dict[str, object]) -> None:
    try:
        CONV_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONV_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(CONV_PATH)
    except OSError:
        pass


def _clean_page(raw: object) -> Optional[Dict[str, str]]:
    """从 page_context 里抽 url / title / favicon（只留这三个，别把正文存进来）。"""
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()[:500]
    title = str(raw.get("title") or "").strip()[:200]
    favicon = str(raw.get("favicon") or "").strip()[:500]
    if not favicon and url:
        try:
            from urllib.parse import urlsplit

            parts = urlsplit(url)
            if parts.scheme in ("http", "https") and parts.netloc:
                favicon = f"{parts.scheme}://{parts.netloc}/favicon.ico"
        except ValueError:
            favicon = ""
    if not (url or title):
        return None
    return {"url": url, "title": title, "favicon": favicon}


def _clean_page_context_snapshot(raw: object) -> Optional[Dict[str, str]]:
    """2026-12-19 dev23：侧边栏对话的来源页面快照（供网页端「接着聊」时带回去）。

    只存文本类字段：url/title/text(≤6000)/selection(≤1000)/favicon。
    **不存截图、html、elements、pdf 全文**（太大；也不重复存页面 DOM）。
    """
    if not isinstance(raw, dict) or raw.get("is_login"):
        return None
    out: Dict[str, str] = {}
    for key, limit in (("url", 800), ("title", 300), ("text", 6000), ("selection", 1000), ("favicon", 600)):
        val = str(raw.get(key) or "").strip()
        if val:
            out[key] = val[:limit]
    return out or None


def _summary(item: Dict[str, object]) -> Dict[str, object]:
    return {
        "id": item.get("id"),
        "title": item.get("title") or "",
        "created_at": item.get("created_at") or "",
        "updated_at": item.get("updated_at") or "",
        "turns": int(item.get("turns") or 0),
        "preview": item.get("preview") or "",
        "page": item.get("page") or None,
        "image_count": sum(
            len(m.get("images") or [])
            for m in (item.get("messages") or [])
            if isinstance(m, dict)
        ),
    }


def record_turn(result: Dict[str, object], page_context: object = None) -> Optional[Dict[str, object]]:
    """把一次问答（chat.ask 的返回对象）写进会话记录。失败静默（不影响问答）。"""
    try:
        if not isinstance(result, dict):
            return None
        sid = str(result.get("session_id") or "").strip()
        query = str(result.get("query") or "").strip()
        answer = str(result.get("answer") or "")
        if not sid or not query:
            return None
        now_ms = int(time.time() * 1000)
        with _LOCK:
            data = _load()
            items = data["items"]
            item = items.get(sid)
            if not isinstance(item, dict):
                item = {
                    "id": sid,
                    "title": "",
                    "created_at": _now_iso(),
                    "updated_at": _now_iso(),
                    "page": None,
                    "turns": 0,
                    "preview": query[:120],
                    "messages": [],
                }
            messages = item.get("messages")
            if not isinstance(messages, list):
                messages = []
            user_msg: Dict[str, object] = {"role": "user", "content": query, "time": now_ms}
            # 2026-12-19 v2 dev23：随消息上传的图片 URL（/api/chat-images/<sha>.<ext>）
            raw_imgs = result.get("user_images")
            if isinstance(raw_imgs, list) and raw_imgs:
                imgs = [str(x) for x in raw_imgs if isinstance(x, str)][:4]
                if imgs:
                    user_msg["images"] = imgs
            messages.append(user_msg)
            meta: Dict[str, object] = {}
            for key in _META_FIELDS:
                if result.get(key) not in (None, "", [], {}):
                    meta[key] = result.get(key)
            meta["reasoning"] = str(result.get("reasoning") or "")[:6000]
            meta["reasoning_ms"] = result.get("reasoning_ms") or 0
            if result.get("title"):
                meta["title"] = str(result.get("title"))[:120]
            if result.get("unknown"):
                meta["unknown"] = True
                meta["answerable"] = False
            messages.append({"role": "assistant", "content": answer, "time": now_ms, "meta": meta})
            item["messages"] = messages[-_MAX_MESSAGES:]
            item["turns"] = sum(1 for m in item["messages"] if m.get("role") == "assistant")
            new_title = str(result.get("title") or "").strip()[:120]
            if new_title:
                item["title"] = new_title
            if not item.get("title"):
                item["title"] = (query[:28] + ("…" if len(query) > 28 else "")) or "新对话"
            page = _clean_page(page_context)
            if page and not item.get("page"):
                item["page"] = page
            elif page and page.get("url"):
                # 页面变了（同一会话跨页面）时以最新页为准，favicon 跟着换
                old = item.get("page") or {}
                if page.get("url") != old.get("url"):
                    item["page"] = page
            # dev23：存来源页面文本快照 → 网页端继续侧边栏对话时随 page_context 带回
            snapshot = _clean_page_context_snapshot(page_context)
            if snapshot:
                item["page_context"] = snapshot
            item["updated_at"] = _now_iso()
            items[sid] = item
            # 裁掉最旧的多余会话
            if len(items) > _MAX_CONVERSATIONS:
                ordered = sorted(items.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""))
                for old_id, _ in ordered[: len(items) - _MAX_CONVERSATIONS]:
                    items.pop(old_id, None)
            _save(data)
            return _summary(item)
    except Exception:  # noqa: BLE001 - 对话记录绝不能影响问答
        return None


def list_conversations(limit: int = 60) -> List[Dict[str, object]]:
    """按 updated_at 倒序返回会话摘要（不含 messages 正文）。"""
    with _LOCK:
        data = _load()
        items = list((data.get("items") or {}).values())
    items.sort(key=lambda it: str((it or {}).get("updated_at") or ""), reverse=True)
    return [_summary(it) for it in items[: max(1, min(int(limit or 60), 200))]]


def get_conversation(session_id: str) -> Optional[Dict[str, object]]:
    """返回完整会话（含 messages）。找不到返回 None。"""
    sid = str(session_id or "").strip()
    if not sid or len(sid) > 80:
        return None
    with _LOCK:
        data = _load()
        item = (data.get("items") or {}).get(sid)
    if not isinstance(item, dict):
        return None
    out = dict(item)
    out.update(_summary(item))
    return out


def delete_conversation(session_id: str) -> bool:
    sid = str(session_id or "").strip()
    if not sid:
        return False
    with _LOCK:
        data = _load()
        items = data.get("items") or {}
        existed = sid in items
        if existed:
            items.pop(sid, None)
            _save(data)
        return existed


def history_for_session(session_id: str) -> List[Dict[str, str]]:
    """给 SessionStore 的持久化兜底：从会话记录恢复 [{role, content}]（最近 60 条）。"""
    conv = get_conversation(session_id)
    if not conv:
        return []
    out: List[Dict[str, str]] = []
    for m in (conv.get("messages") or [])[-60:]:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "")
        content = str(m.get("content") or "")
        if role in ("user", "assistant") and content:
            out.append({"role": role, "content": content})
    return out


def stats() -> Dict[str, object]:
    with _LOCK:
        data = _load()
        items = list((data.get("items") or {}).values())
    return {"count": len(items), "path": str(CONV_PATH)}
