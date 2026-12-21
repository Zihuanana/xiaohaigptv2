import json
import os
import logging
import re
import threading
import uuid
from collections import OrderedDict
from datetime import datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse

from .config import (
    DIALOG_LOG_DIR,
    FREE_ANSWER_MIN_REFERENCE,
    FREE_ANSWER_MIN_REFERENCE_TYPES,
    LLM_FREE_ANSWER,
    deepseek_web_settings,
)

from .composition import (
    AnswerComposer,
    ExtractiveComposer,
    ModelRefusal,
    _looks_like_refusal,
    configured_composer,
    rewrite_search_query,
    validate_composition,
)
from .deepseek_web import WebToolError, WebToolRefusal, build_web_answer
from .page_context import normalize_page_context
from .context_builder import build_citation_metadata, build_context_packet, build_visual_evidence
from .retrieval import rewrite_query_with_glossary
from .search import search_web_tiered, sort_by_tier


FOLLOW_UP_MARKERS = ("那", "这个", "它", "还有", "上面", "刚才", "呢", "具体", "怎么办", "为什么")
CORRECTION_PATTERNS = (
    re.compile(r"(?:我说的是|我是说|指的是|应该是)\s*([^，。！？；]+)"),
    re.compile(r"不是[^，。！？；]+[，,；;]\s*(?:是|而是)\s*([^，。！？；]+)"),
)

# v1.7 实时信息兜底：LLM 对天气/新闻/票价等实时问题可能倾向拒答而非 need_web，
# query 命中这些词且 judgment=refuse 时，后端强制尝试联网（兜底，非硬约束）。
REALTIME_TERMS = ("天气", "新闻", "最新", "预报", "今天", "明天", "实时", "温度", "台风", "降雨", "雨", "气温")
# 学校固定文件类（校历/作息/教学安排…）：不属于实时信息，禁止被 REALTIME_TERMS 兜底强制联网
#（"最新校历"这类问题本地知识库有内容，搜出来往往是对外省校本部的不适用信息）
SCHEDULE_TERMS = ("校历", "作息", "教学安排", "培养方案", "报到安排", "上课时间", "放假", "开学时间")


def _compose_web_answer(query: str, results: List[Dict[str, object]]) -> Dict[str, object]:
    """Assemble a web-search answer deterministically (no second LLM call).

    The internet results are quoted as-is with W1..Wn citations. When the
    search carried site_tier tags and no official source matched, a note is
    appended so the user knows the answer is not from the school (v1.4).
    """
    lines = [f"**联网搜索结果**（关于「{query}」）："]
    for index, item in enumerate(results, start=1):
        title = str(item.get("title") or "").strip()
        snippet = (str(item.get("snippet") or "") or title).strip()
        link = str(item.get("link") or "").strip()
        lines.append(f"{index}. **{title}**：{snippet} [W{index}]")
        if link:
            lines.append(f"   来源：{link}")
    lines.append("")
    has_tier = any("site_tier" in item for item in results)
    has_official = any(str(item.get("site_tier")) == "official" for item in results)
    if has_tier and not has_official:
        lines.append("以下为全网公开信息，非学校官方发布，请以官方为准。")
    lines.append("以上结果来自互联网搜索，并非学校官方信息，仅供参考。你可以点击下方「问师哥师姐」，让学长学姐给你更贴近校园的解答；也可以换个问法试试。以学校最新通知为准。")
    return {
        "answer": "\n".join(lines),
        "citations": [f"W{index}" for index in range(1, len(results) + 1)],
        "claims": [],
        "unresolved": ["联网搜索结果未经学校官方核实，仅供参考"],
    }


def _search_web_results(query: str) -> Tuple[Optional[List[Dict[str, object]]], Optional[str], Optional[str]]:
    """Run the tiered web search and stable-sort results by source priority.

    Query pipeline (v1.6):
      1. glossary rewrite with for_web=True — colloquial terms become full names
         even when rewrite=false for local retrieval ("园区"→"海南陵水黎安国际
         教育创新试验区"), because a web engine has no corpus-frequency signal.
      2. LLM rewrite (rewrite_search_query) — organizes the glossary-rewritten
         text into a short keyword query; silently falls back on failure/missing
         key. Only affects the outbound search query, never local retrieval.

    Returns (results, search_tier_used, search_query_used); the first two are
    None when search is disabled or every stage failed. Shared by the
    can_generate=False path and the LLM-refusal fallback so the search is only
    attempted once per ask.
    """
    glossary_query = rewrite_query_with_glossary(query, for_web=True)
    search_query = rewrite_search_query(glossary_query)
    tiered = search_web_tiered(search_query)
    if not tiered:
        return None, None, search_query
    return sort_by_tier(tiered["results"]), tiered.get("search_tier_used"), search_query


def _build_web_citation_payload(
    query: str, web_results: List[Dict[str, object]]
) -> Tuple[Dict[str, object], List[str], Dict[str, object]]:
    """Compose the web-search answer plus its W-series citations/metadata.

    Returns (composition, citations, citation_metadata); used by both the
    unknown-question path and the LLM-refusal fallback.
    """
    composition = _compose_web_answer(query, web_results)
    citations = [str(item) for item in composition.get("citations", [])]
    citation_metadata = {
        f"W{index}": {
            "evidence_id": f"W{index}",
            "title": item.get("title"),
            "file_path": None,
            "type": "link",
            "image_thumb": None,
            "url": item.get("link"),
            "page": None,
            "authority": "web_search",
            "assertion_policy": None,
            "chunk_type": "web_search",
            "excerpt": (str(item.get("snippet") or "")[:300]),
        }
        for index, item in enumerate(web_results, start=1)
    }
    return composition, citations, citation_metadata


SAFETY_REFUSAL_TEXT = (
    "这个问题没有通过内容安全审核，我无法作答。请换一个与校园学习生活相关的问题。"
)


def _safety_refusal_composition() -> Dict[str, object]:
    return {
        "answer": SAFETY_REFUSAL_TEXT,
        "citations": [],
        "claims": [],
        "unresolved": ["内容安全审核未通过"],
        "judgment": "refuse",
        "refusal_kind": "safety",
        "confidence": "low",
    }


def _site_tier(url: str) -> str:
    """联网来源分级（前端徽标）：cuc.edu.cn=官方；公众号=wechat；其他=web。"""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        host = ""
    if host.endswith("cuc.edu.cn"):
        return "official"
    if host.endswith("mp.weixin.qq.com"):
        return "wechat"
    return "web"


def _safe_emit(emit, event: str, payload: Optional[Dict[str, object]] = None) -> None:
    """SSE 回调保护：回调异常绝不能影响问答主流程。"""
    if emit is None:
        return
    try:
        emit(event, payload or {})
    except Exception:  # pragma: no cover - defensive
        pass


_ALLOWED_ACTION_TYPES = {"open", "download", "click"}


def _clean_actions(raw: object) -> List[Dict[str, str]]:
    """规整模型给的 actions（插件渲染成按钮，用户点了才执行）；非法项直接丢弃。

    2026-12-18 dev10：只允许 open(打开链接) / download(下载文件) / click(点页面按钮)；
    url 必须是 http(s)，click 必须有 text。最多 3 个。
    """
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:3]:
        if not isinstance(item, dict):
            continue
        typ = str(item.get("type") or "").strip().lower()
        if typ not in _ALLOWED_ACTION_TYPES:
            continue
        label = str(item.get("label") or "").strip()[:80] or {
            "open": "打开链接", "download": "下载文件", "click": "点击页面按钮"}.get(typ, "操作")
        action: Dict[str, str] = {"type": typ, "label": label}
        if typ in {"open", "download"}:
            url = str(item.get("url") or "").strip()
            if not re.match(r"^https?://", url, re.I):
                continue
            action["url"] = url[:800]
        else:
            text = str(item.get("text") or "").strip()[:80]
            if not text:
                continue
            action["text"] = text
        out.append(action)
    return out


def _build_navigation_payload(composition: Dict[str, object], query: str, preview: Optional[Dict[str, object]] = None) -> Optional[Dict[str, object]]:
    """dev20：把模型 JSON 的 navigation spec（或 query 启发式）转成前端导航卡数据；失败返回 None。

    - 主链路：模型在 JSON 里给 ``navigation: {origin, destination, reason}``；
    - 兜底：模型没给时用 navigation.analyze_navigation_request(query) 粗解析（只认明确的地名 + 导航词）；
    - 起点没说：先用启发式解析到的起点，否则默认「中国传媒大学海南国际学院」出发
      （除非终点就是校区本身 —— 那样起终点相同，不出导航卡）。
    """
    try:
        from .navigation import analyze_navigation_request, build_navigation, resolve_place
    except Exception:  # noqa: BLE001
        return None
    try:
        # dev24：导航先行 —— 若 _navigation_preview 已按地名表解析好起终点，直接按它建导航卡
        if isinstance(preview, dict):
            pv_o = (preview.get("origin") or {}).get("name") or ""
            pv_d = (preview.get("destination") or {}).get("name") or ""
            if pv_d:
                pv_nav = build_navigation({"origin": pv_o, "destination": pv_d})
                if isinstance(pv_nav, dict) and pv_nav.get("ok"):
                    pv_nav["origin_defaulted"] = bool(preview.get("origin_defaulted"))
                    spec0 = composition.get("navigation") if isinstance(composition, dict) else None
                    if isinstance(spec0, dict) and spec0.get("reason"):
                        pv_nav["reason"] = str(spec0.get("reason"))[:240]
                    return pv_nav
        spec = composition.get("navigation") if isinstance(composition, dict) else None
        ana: Optional[Dict[str, object]] = None
        origin_raw = ""
        if isinstance(spec, dict):
            spec = dict(spec)
            origin_raw = str(spec.get("origin") or spec.get("from") or spec.get("起点") or spec.get("出发地") or "").strip()
            dest_raw = str(spec.get("destination") or spec.get("to") or spec.get("终点") or spec.get("目的地") or "").strip()
            spec["origin"] = origin_raw
            spec["destination"] = dest_raw
            if not dest_raw:
                spec = None
        if isinstance(spec, dict):
            if not origin_raw:
                ana = analyze_navigation_request(query) or {}
                if ana.get("origin"):
                    spec["origin"] = ana["origin"]
                if not str(spec.get("origin") or "").strip():
                    try:
                        dest_place = resolve_place(str(spec.get("destination") or ""))
                    except Exception:  # noqa: BLE001
                        dest_place = None
                    if dest_place and str(dest_place.get("id") or "") != "cuc_hainan":
                        spec["origin"] = "中国传媒大学海南国际学院"
            nav = build_navigation(spec)
            if isinstance(nav, dict) and nav.get("ok"):
                nav["origin_defaulted"] = not bool(origin_raw)
                # dev22：把模型给的地名解析理由（思维链验证）带进导航卡展示
                if spec.get("reason"):
                    nav["reason"] = str(spec.get("reason"))[:240]
                return nav
        # 兜底：模型没给 navigation spec，但 query 是明确「从 A 到 B / 去 X」的导航请求
        if ana is None:
            ana = analyze_navigation_request(query) or {}
        if ana.get("ready") and ana.get("origin") and ana.get("destination"):
            nav = build_navigation({"origin": ana["origin"], "destination": ana["destination"]})
            if isinstance(nav, dict) and nav.get("ok"):
                nav["origin_defaulted"] = False
                return nav
        return None
    except Exception:  # noqa: BLE001
        return None


def _navigation_preview(query: str) -> Optional[Dict[str, object]]:
    """dev24：导航先行 —— 用导航模块先解析起终点（含 detail），写进 context 让模型组织语言时直接引用。

    只给模型看的精简信息（不放链接/坐标）；最终给前端的 navigation 仍由 _build_navigation_payload 生成。
    例：「麦当劳怎么走」→ destination.detail = "…8号食堂负一层…"，模型就不会再说「材料里没写麦当劳」。
    """
    try:
        from .navigation import analyze_navigation_request, build_navigation
    except Exception:  # noqa: BLE001
        return None
    try:
        ana = analyze_navigation_request(query)
        if not isinstance(ana, dict) or not ana.get("destination"):
            return None
        dest_place = ana.get("destination_place")
        if not isinstance(dest_place, dict):
            return None
        origin_place = ana.get("origin_place") if isinstance(ana.get("origin_place"), dict) else None
        origin_defaulted = False
        origin_spec = str(ana.get("origin") or "") if origin_place else ""
        if not origin_spec and str(dest_place.get("id") or "") != "cuc_hainan":
            # 没说起点 → 默认从海南校区出发（与 _build_navigation_payload 的默认一致）
            origin_spec = "中国传媒大学海南国际学院"
            origin_defaulted = True
        nav = None
        if origin_spec:
            nav = build_navigation({"origin": origin_spec,
                                    "destination": str(ana.get("destination") or dest_place.get("name") or "")})
            if not (isinstance(nav, dict) and nav.get("ok")):
                nav = None
        o = (nav or {}).get("origin") or origin_place
        dpl = (nav or {}).get("destination") or dest_place
        modes = [str(m.get("label") or m.get("id") or "") for m in ((nav or {}).get("modes") or []) if m.get("available")]
        sh = (nav or {}).get("shuttle") or {}
        return {
            "note": ("以下是系统导航模块按校园地名表预先解析的结果（地名已核对）。回答请直接采用这里的规范地名与 detail，"
                     "不要再写「材料里没写 / 不确定 / 线路图没标」；navigation 的 origin/destination 也照这里填。"),
            "user_said": {"origin": str(ana.get("origin") or ""), "destination": str(ana.get("destination") or "")},
            "origin": ({"name": o.get("name"), "detail": o.get("detail")} if isinstance(o, dict) else None),
            "destination": {"name": dpl.get("name"), "detail": dpl.get("detail")},
            "origin_defaulted": origin_defaulted,
            "default_mode": (nav or {}).get("default_mode"),
            "modes": modes,
            "shuttle_hours": sh.get("hours"),
            "shuttle_available_now": sh.get("available_now"),
        }
    except Exception:  # noqa: BLE001
        return None


def normalize_confidence(value: object) -> Optional[str]:
    v = str(value or "").strip().lower()
    return v if v in {"high", "medium", "low"} else None


def normalize_uncertain(value: object) -> List[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: List[str] = []
    for item in value[:6]:
        text = str(item).strip()
        if text:
            out.append(text)
    return out


def suggestions_from_context(context: Dict[str, object], limit: int = 3) -> List[Dict[str, object]]:
    """拒答 / 部分回答时给用户的「下一步可看」：来自已检索到的站内资料（不是新事实）。"""
    out: List[Dict[str, object]] = []
    seen = set()
    for item in (context.get("evidence") or [])[: limit * 2]:
        title = str(item.get("title") or "").strip()
        url = str(item.get("source_url") or "").strip()
        if not title or title in seen:
            continue
        seen.add(title)
        out.append({"title": title, "url": url})
        if len(out) >= limit:
            break
    return out


class SessionStore:
    # 2026-12-18 dev9：长上下文 —— 多轮记忆 4 轮 → 8 轮
    # 2026-12-18 dev20：「长程对话」—— 8 轮 → 40 轮；内存丢失时从 data/conversations.json 兜底恢复
    def __init__(self, max_turns: int = 40, max_sessions: int = 500):
        self.max_turns = max_turns
        self.max_sessions = max_sessions
        self._sessions: "OrderedDict[str, List[Dict[str, object]]]" = OrderedDict()
        self._lock = threading.Lock()
        self.last_updated_at: Optional[str] = None

    def stats(self) -> Dict[str, object]:
        """Lightweight runtime stats for the admin panel (T2)."""
        with self._lock:
            return {
                "count": len(self._sessions),
                "max_sessions": self.max_sessions,
                "max_turns": self.max_turns,
                "last_updated_at": self.last_updated_at,
            }

    def history(self, session_id: str) -> List[Dict[str, object]]:
        with self._lock:
            if session_id in self._sessions:
                history = list(self._sessions[session_id])
                self._sessions.move_to_end(session_id)
                return history
        # 2026-12-21 2.0.1：对话只保存在浏览器本机。服务端不再从 data/conversations.json 恢复历史；
        # 网页端会把本机对话历史随请求的 history 字段带来（见 ChatService.ask 的 history_override）。
        return []

    def append(self, session_id: str, query: str, answer: str, citations: List[str]) -> None:
        with self._lock:
            history = self._sessions.setdefault(session_id, [])
            history.append({"role": "user", "content": query})
            history.append({"role": "assistant", "content": answer, "citations": citations})
            self._sessions[session_id] = history[-self.max_turns * 2:]
            self._sessions.move_to_end(session_id)
            while len(self._sessions) > self.max_sessions:
                self._sessions.popitem(last=False)
            self.last_updated_at = datetime.now().isoformat(timespec="seconds")

    def reset(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)
            self.last_updated_at = datetime.now().isoformat(timespec="seconds")

    def clear_all(self) -> None:
        """Clear every in-memory session (T1).

        Memory only: never touches persistent dialog logs under data/logs/.
        """
        with self._lock:
            self._sessions.clear()
            self.last_updated_at = datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 全局对话自动存档（T3）：data/logs/<session_id>.md
# 与 SessionStore（内存运行时）严格分离——清空会话不影响已落盘日志。
# MD 即纯文本格式，同一文件可直接当 .txt 查看，无需额外转换。
# ---------------------------------------------------------------------------
_HEADER_WRITTEN: "set[str]" = set()
_HEADER_LOCK = threading.Lock()


def _append_dialog_log(
    session_id: str,
    role: str,
    text: str,
    metadata: Optional[Dict[str, object]] = None,
) -> None:
    """Append one turn (user or ai) to data/logs/<session_id>.md.

    Best-effort by design: any failure is logged as a warning and swallowed so
    dialog logging can never block or break Q&A.

    2026-12-21 2.0.1 隐私整改：对话只存在浏览器本机，服务端不再落盘对话日志。
    """
    return
    try:
        DIALOG_LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = DIALOG_LOG_DIR / f"{session_id}.md"
        timestamp = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        if metadata:
            # 轮次块后跟空行再放 metadata 注释，保证每块之间有空行分隔（MD 规范）
            block = [
                f"## {timestamp} | {role}",
                str(text),
                "",
                "<!-- metadata: " + json.dumps(metadata, ensure_ascii=False) + " -->",
                "",
                "",
            ]
        else:
            block = [f"## {timestamp} | {role}", str(text), "", ""]
        with _HEADER_LOCK:
            first_time = session_id not in _HEADER_WRITTEN and not path.exists()
            if first_time:
                _HEADER_WRITTEN.add(session_id)
        with open(path, "a", encoding="utf-8") as fh:
            if first_time:
                fh.write(
                    f"# 对话日志：{session_id}\n\n"
                    f"- 创建时间：{timestamp}\n"
                    f"- 来源：XiaohaiGPT 新生问答（campus-onboarding-copilot）\n"
                    f"- 说明：本文件为纯文本 Markdown（MD 即文本格式，可直接当 .txt 查看）\n\n"
                )
            fh.write("\n".join(block))
    except Exception as exc:  # pragma: no cover - defensive
        logging.getLogger(__name__).warning("dialog log append failed for %s: %s", session_id, exc)


def contextualize_query(query: str, history: List[Dict[str, object]]) -> str:
    for pattern in CORRECTION_PATTERNS:
        match = pattern.search(query)
        if match:
            return match.group(1).strip()
    user_messages = [str(item.get("content", "")) for item in history if item.get("role") == "user"]
    if not user_messages:
        return query
    compact = re.sub(r"\s+", "", query)
    looks_like_follow_up = any(marker in compact[:12] for marker in FOLLOW_UP_MARKERS)
    if not looks_like_follow_up:
        return query
    return f"{user_messages[-1]}；追问：{query}"


class GroundedChatService:
    def __init__(
        self,
        retriever: object,
        composer: Optional[AnswerComposer] = None,
        sessions: Optional[SessionStore] = None,
        provider_status: Optional[Dict[str, object]] = None,
    ):
        if composer is None:
            composer, detected_status = configured_composer()
            provider_status = provider_status or detected_status
        self.retriever = retriever
        self.composer = composer
        self.sessions = sessions or SessionStore()
        self.provider_status = provider_status or {"mode": "custom", "adapter": composer.name}
        self.fallback = ExtractiveComposer()

    def ask(
        self,
        query: str,
        session_id: Optional[str] = None,
        profile: Optional[Dict[str, str]] = None,
        top_k: int = 6,
        emit=None,
        page_context: Optional[Dict[str, object]] = None,
        images: Optional[List[str]] = None,
        history_override: Optional[List[Dict[str, object]]] = None,
    ) -> Dict[str, object]:
        session_id = session_id or uuid.uuid4().hex
        _safe_emit(emit, "phase", {"phase": "retrieval"})
        _append_dialog_log(session_id, "user", query)
        if isinstance(history_override, list):
            # 2026-12-21 2.0.1：网页端把本机保存的对话历史随请求带来，服务端不保存会话
            history = []
            for item in history_override[-self.sessions.max_turns * 2:]:
                if not isinstance(item, dict):
                    continue
                role = str(item.get("role") or "")
                content = str(item.get("content") or "").strip()
                if role in ("user", "assistant") and content:
                    history.append({"role": role, "content": content[:8000]})
        else:
            history = self.sessions.history(session_id)
        retrieval_query = contextualize_query(query, history)
        retrieval_query = rewrite_query_with_glossary(retrieval_query)
        effective_profile = dict(profile or {})
        if "研究生" in query:
            effective_profile["student_level"] = "graduate"
        elif "本科" in query:
            effective_profile["student_level"] = "undergraduate"
        retrieval = self.retriever.search(retrieval_query, top_k, effective_profile)
        if retrieval_query != query and retrieval.get("results"):
            top_explanation = retrieval["results"][0].get("score_explanation", {})
            coverage = top_explanation.get("concept_coverage")
            if coverage is not None and float(coverage) < 0.6:
                retrieval["answerability"] = "insufficient_contextual_evidence"
                retrieval["insufficient_reason"] = "top_evidence_does_not_cover_enough_of_the_prior_topic"
        retrieval["query"] = query
        context = build_context_packet(retrieval, history)
        # v2（2026-12）：浏览器插件上报的当前页面上下文（可选）
        page_ctx = normalize_page_context(page_context)
        if page_ctx:
            context["page_context"] = page_ctx
        # 2026-12-19 v2 dev23：用户随消息上传的图片（data:image/...;base64）。作为 context 传给
        # composer，由它转换成 image_url 随 user 消息发出；有图时不能因为「知识库没命中」去联网。
        try:
            user_images = [
                str(x) for x in (images or [])
                if isinstance(x, str) and x.startswith("data:image/")
            ][:4]
        except Exception:  # noqa: BLE001
            user_images = []
        if user_images:
            context["user_images"] = user_images
            # 2026-12-19 dev24：带图片的追问常与知识库无关（如课件公式题）。若检索判为证据不足
            # （insufficient_*），清掉这些弱证据 —— 否则模型会硬引「毕业典礼 / 游泳规定」之类无关材料。
            if str(retrieval.get("answerability") or "").startswith("insufficient"):
                context["evidence"] = []
                context["evidence_signal"] = False
        # 2026-12-18 dev20：公众号文章补充检索（RAG 之外）——关键词命中具体文章 → 服务器端 fetch 正文 → 追加为证据
        # 2026-12-21（2.0.2）：全量 819 行 CSV（2019–2026）已入库；关键词匹配为空时，
        # 让 LLM 把自然问句改写成检索关键词再匹配一次（CAMPUS_WECHAT_LLM_SEARCH=0 可关）。
        try:
            from .wechat_articles import match_wechat_evidence
            wechat_ev = match_wechat_evidence(query, limit=2)
            wechat_keywords: List[str] = []
            if not wechat_ev and os.getenv("CAMPUS_WECHAT_LLM_SEARCH", "1").strip().lower() not in {"0", "false", "off", "no"}:
                try:
                    from .wechat_articles import llm_search_keywords, match_articles
                    wechat_keywords = llm_search_keywords(retrieval_query or query)
                    if wechat_keywords:
                        # 逐个关键词匹配（不能拼接：拼接后 coverage 分母变大，单篇文章覆盖不到 50% 会全被拒）
                        for kw in wechat_keywords:
                            if not match_articles(kw, 2):
                                continue
                            wechat_ev = match_wechat_evidence(kw, limit=2)
                            if wechat_ev:
                                context["wechat_search_keywords"] = wechat_keywords
                                context["wechat_search_used_keyword"] = kw
                                break
                except Exception:  # noqa: BLE001 - LLM 协助检索失败不影响原流程
                    wechat_ev = []
            if wechat_ev:
                ev = list(context.get("evidence") or [])
                start = len(ev) + 1
                for i, item in enumerate(wechat_ev):
                    it = dict(item)
                    it["evidence_id"] = "S%d" % (start + i)
                    ev.append(it)
                context["evidence"] = ev
                context["evidence_signal"] = True
                context["can_generate"] = True
                context["wechat_articles"] = [
                    {"title": str(it.get("title") or ""), "url": str(it.get("source_url") or "")}
                    for it in wechat_ev
                ]
        except Exception:  # noqa: BLE001 - 补充检索失败绝不影响问答
            pass
        # 2026-12-18 dev24：导航先行 —— 在模型组织语言之前，先按地名表把起终点 / 地标 detail 解析好写进 context，
        # 模型就能直接说「麦当劳在 8 号食堂负一层」，而不是硬扯「材料里没写」。
        try:
            nav_preview = _navigation_preview(query)
            if nav_preview:
                context["navigation_preview"] = nav_preview
        except Exception:  # noqa: BLE001
            pass
        can_generate = context.get("can_generate", False)

        # v1.7 生成链路架构：检索负责找、LLM 负责判。
        # LLM_FREE_ANSWER=1（默认上线）= 新链路：检索降为候选召回（top_k 8），
        # 拆除 can_generate 硬阈值，LLM 一次输出 answer+软 judgment 自主判断，
        # 联网由 LLM 意图 + 空结果硬触发兜底。=0 = 旧链路（现状，保留回退）。
        if LLM_FREE_ANSWER:
            return self._ask_free_answer(
                session_id, query, retrieval_query, retrieval, context, history, effective_profile, emit=emit
            )

        warning: Optional[str] = None
        composer_used = self.composer.name
        source = "corpus"
        search_results: Optional[List[Dict[str, object]]] = None
        search_tier_used: Optional[str] = None
        search_query_used: Optional[str] = None
        web_results: Optional[List[Dict[str, object]]] = None
        web_tried = False

        # v1.3：未知问题（语料判定不可生成）优先尝试联网搜索（可选，需
        # SEARCH_API_KEY）。搜索成功则返回联网回答（source=web_search），不硬性
        # 拒答；未配置或失败则走下方 LLM 合规拒答 / 软拒答（source=refusal）。
        if not can_generate:
            web_results, search_tier_used, search_query_used = _search_web_results(query)
            web_tried = True
            if web_results:
                composition, citations, citation_metadata = _build_web_citation_payload(query, web_results)
                self.sessions.append(session_id, query, str(composition["answer"]), citations)
                _append_dialog_log(
                    session_id,
                    "ai",
                    str(composition["answer"]),
                    {"source": "web_search", "answerable": False, "composer": composer_used},
                )
                return {
                    "session_id": session_id,
                    "query": query,
                    "retrieval_query": retrieval_query,
                    "answer": composition["answer"],
                    "answerable": False,
                    "unknown": True,
                    "answerability": retrieval["answerability"],
                    "insufficient_reason": retrieval.get("insufficient_reason"),
                    "citations": citations,
                    "citation_metadata": citation_metadata,
                    "visual_evidence": build_visual_evidence(retrieval),
                    "claims": [],
                    "unresolved": composition.get("unresolved", []),
                    "composer": composer_used,
                    "composer_warning": None,
                    "evidence": [],
                    "conversation_turns": len(history) // 2 + 1,
                    "source": "web_search",
                    "search_results": web_results,
                    "search_tier_used": search_tier_used,
                    "web_search_query": search_query_used,
                }

        # v1.6：强相关导航型证据（resource/official navigation_only，如校历）
        # 直接走抽取式导航回答——这类证据只有资源定位、无正文可断言，交给 LLM
        # 容易输出拒答语并误触发联网；导航回答确定且稳定（source 恒为 corpus）。
        strong_navigation = bool(
            can_generate
            and context.get("response_mode") == "supported_with_context"
            and bool(context.get("evidence"))
            and context["evidence"][0].get("assertion_policy") == "navigation_only"
        )
        try:
            if strong_navigation:
                # 只保留 navigation_only 证据，让 fallback 走导航型回答分支——
                # 否则 eligible 里其它弱相关文本证据（如问答库"校门口打车"）会
                # 抢占答案，答非所问。
                nav_context = dict(context)
                nav_context["evidence"] = [
                    item for item in context["evidence"]
                    if item.get("assertion_policy") == "navigation_only"
                ]
                composition = self.fallback.generate(nav_context)
                composer_used = self.fallback.name
            else:
                composition = self.composer.generate(context)
            valid, errors = validate_composition(composition, context)
            if not valid:
                warning = "model_output_failed_grounding_validation:" + ",".join(errors)
                composition = self.fallback.generate(context)
                composer_used = self.fallback.name
        except Exception as exc:
            # 必须记下异常类型与摘要：否则降级原因（JSON 解析失败 / 超时 / 鉴权）
            # 完全不可见，排查只能靠猜（2026-09-11 教训：25% 回答降级却查不出原因）
            warning = "model_provider_unavailable_fallback_used:" + type(exc).__name__ + ":" + str(exc)[:160]
            composition = self.fallback.generate(context)
            composer_used = self.fallback.name

        citations = [str(item) for item in composition.get("citations", [])]
        can_generate = context.get("can_generate", False)
        citation_metadata = build_citation_metadata(context)
        # Visual evidence (images/QR) is a separate channel: it is returned even
        # on refusal as "相关图片佐证" cards, but never makes a query answerable.
        visual_evidence = build_visual_evidence(retrieval)
        # v1.3：即使检索判定可生成，LLM 仍可能因证据不足而输出拒答语——此时统一
        # 按拒答处理（answerable=false、source=refusal、清空语料引用），保证前端
        # 语义一致（不会出现 answerable=true 但内容是拒答文案的情况）。
        answered = bool(can_generate) and not _looks_like_refusal(str(composition.get("answer", "")))
        if not answered:
            # v1.4.1：LLM 拒答（含 can_generate=True 但证据不足输出拒答的场景）同样
            # 尝试联网搜索兜底；can_generate=False 时 143 行已搜过（web_tried），
            # 不再重复搜索。搜索成功则用联网回答覆盖（source=web_search、W 系列引用），
            # 搜索无果才保留原拒答（source=refusal）。
            if not web_tried:
                web_results, search_tier_used, search_query_used = _search_web_results(query)
                web_tried = True
            if web_results:
                composition, citations, citation_metadata = _build_web_citation_payload(query, web_results)
                source = "web_search"
                search_results = web_results
            else:
                source = "refusal"
                citations = []
                citation_metadata = {}
        self.sessions.append(session_id, query, str(composition["answer"]), citations)
        _append_dialog_log(
            session_id,
            "ai",
            str(composition["answer"]),
            {"source": source, "answerable": answered, "composer": composer_used},
        )
        return {
            "session_id": session_id,
            "query": query,
            "retrieval_query": retrieval_query,
            "answer": composition["answer"],
            "answerable": answered,
            "unknown": not answered,
            "answerability": retrieval["answerability"],
            "insufficient_reason": retrieval.get("insufficient_reason"),
            "citations": citations,
            "citation_metadata": citation_metadata,
            "visual_evidence": visual_evidence,
            "claims": composition.get("claims", []),
            "unresolved": composition.get("unresolved", []),
            "composer": composer_used,
            "composer_warning": warning,
            "evidence": context["evidence"] if answered else [],
            "conversation_turns": len(history) // 2 + 1,
            "source": source,
            "search_results": search_results,
            "search_tier_used": search_tier_used,
            "web_search_query": search_query_used,
        }

    def _compose(self, context: Dict[str, object], emit=None) -> Dict[str, object]:
        """调用 composer；支持流式回调的 composer（OpenAICompatibleComposer）才传 emit。"""
        if emit is not None and getattr(self.composer, "accepts_emit", False):
            return self.composer.generate(context, emit=emit)
        return self.composer.generate(context)

    def _ask_free_answer(
        self,
        session_id: str,
        query: str,
        retrieval_query: str,
        retrieval: Dict[str, object],
        context: Dict[str, object],
        history: List[Dict[str, object]],
        profile: Dict[str, str],
        emit=None,
    ) -> Dict[str, object]:
        """v1.7 新生成链路：检索负责找、LLM 负责判（LLM_FREE_ANSWER=1）。

        流程：
          1. 检索空结果 → 硬触发联网（省一次 LLM）；搜索无果 → 软拒答。
          2. 有候选 → LLM 一次输出 answer + 软 judgment（answer/refuse/need_web）。
          3. judgment=need_web / web_search_needed → 博查 → 结果作为 W 证据喂回
             LLM 二次生成；二次生成失败回退确定性 web 组装。
          4. judgment=refuse → answerable=false、source=refusal（保留 citations，
             用于"材料不相关"的说明，不再强制清空）。
          5. 校验只保留 unknown_citation（防编造）；失败回退 ExtractiveComposer。
        judgment 是意图声明不是判决：缺失/解析失败用启发式兜底，绝不报错。
        """
        warning: Optional[str] = None
        composer_used = self.composer.name
        source = "corpus"
        web_tried = False
        web_results: Optional[List[Dict[str, object]]] = None
        search_tier_used: Optional[str] = None
        search_query_used: Optional[str] = None
        evidence = context.get("evidence", [])

        # ---- 2026-12：用户消息里带 URL → 直接交给 deepseek_read_url / web_search ----
        if deepseek_web_settings().get("enabled") and re.search(r"https?://", query):
            web_answer = self._deepseek_web_answer(
                session_id, query, retrieval_query, retrieval, context, history, emit=emit
            )
            if web_answer is not None:
                return web_answer

        # ---- 检索空结果：硬触发联网（方案 6.2 第 3 条） ----
        # v2：带 page_context 时页面本身就是资料 → 不因为「知识库没命中」去联网，先让模型结合页面答。
        if not evidence and not context.get("page_context") and not context.get("user_images"):
            if deepseek_web_settings().get("enabled"):
                web_answer = self._deepseek_web_answer(
                    session_id, query, retrieval_query, retrieval, context, history, emit=emit
                )
                if web_answer is not None:
                    return web_answer
            web_results, search_tier_used, search_query_used = _search_web_results(query)
            web_tried = True
            if web_results:
                composition, citations, citation_metadata = _build_web_citation_payload(query, web_results)
                source = "web_search"
                self.sessions.append(session_id, query, str(composition["answer"]), citations)
                _append_dialog_log(
                    session_id, "ai", str(composition["answer"]),
                    {"source": "web_search", "answerable": False, "composer": composer_used},
                )
                return {
                    "session_id": session_id,
                    "query": query,
                    "retrieval_query": retrieval_query,
                    "answer": composition["answer"],
                    "answerable": False,
                    "unknown": True,
                    "answerability": retrieval["answerability"],
                    "insufficient_reason": retrieval.get("insufficient_reason"),
                    "citations": citations,
                    "citation_metadata": citation_metadata,
                    "visual_evidence": build_visual_evidence(retrieval),
                    "claims": [],
                    "unresolved": composition.get("unresolved", []),
                    "composer": composer_used,
                    "composer_warning": None,
                    "evidence": [],
                    "conversation_turns": len(history) // 2 + 1,
                    "source": "web_search",
                    "search_results": web_results,
                    "search_tier_used": search_tier_used,
                    "web_search_query": search_query_used,
                    "judgment": "need_web",
                }
            # 搜索无果 → 软拒答（引导问师哥师姐）
            composition = {
                "answer": (
                    f"知识库里暂时没有找到关于「{query}」的可靠材料，联网也没有搜到相关信息。"
                    "你可以① 点击下方「问师哥师姐」，让学长学姐给你权威解答；② 换个问法试试。"
                    "以学校最新通知为准。"
                ),
                "citations": [],
                "claims": [],
                "unresolved": ["本地与联网均未检索到有效材料"],
                "judgment": "refuse",
            }
            source = "refusal"
            citations = []
            citation_metadata = {}
            visual_evidence = build_visual_evidence(retrieval)
            self.sessions.append(session_id, query, str(composition["answer"]), citations)
            _append_dialog_log(
                session_id, "ai", str(composition["answer"]),
                {"source": "refusal", "answerable": False, "composer": composer_used},
            )
            return {
                "session_id": session_id,
                "query": query,
                "retrieval_query": retrieval_query,
                "answer": composition["answer"],
                "answerable": False,
                "unknown": True,
                "answerability": retrieval["answerability"],
                "insufficient_reason": retrieval.get("insufficient_reason"),
                "citations": citations,
                "citation_metadata": citation_metadata,
                "visual_evidence": visual_evidence,
                "claims": [],
                "unresolved": composition.get("unresolved", []),
                "composer": composer_used,
                "composer_warning": None,
                "evidence": [],
                "conversation_turns": len(history) // 2 + 1,
                "source": "refusal",
                "search_results": None,
                "search_tier_used": None,
                "web_search_query": None,
                "judgment": "refuse",
            }

        # ---- 有候选：强导航型证据（navigation_only）直接走抽取式导航回答 ----
        strong_navigation = bool(
            context.get("evidence_signal", False)
            and context.get("response_mode") == "supported_with_context"
            and bool(evidence)
            and evidence[0].get("assertion_policy") == "navigation_only"
        )
        safety_blocked = False
        _safe_emit(emit, "phase", {"phase": "generating"})
        try:
            if strong_navigation:
                nav_context = dict(context)
                nav_context["evidence"] = [
                    item for item in evidence
                    if item.get("assertion_policy") == "navigation_only"
                ]
                composition = self.fallback.generate(nav_context)
                composer_used = self.fallback.name
            else:
                composition = self._compose(context, emit)
            valid, errors = validate_composition(composition, context)
            if not valid:
                warning = "model_output_failed_grounding_validation:" + ",".join(errors)
                # 2026-12-18：自动重试一次。用户手动点「重新提问」往往就正常了
                # （实测 01:44 一次校验失败落抽取式答非所问，01:44:53 重试即正常）；
                # 直接落 ExtractiveComposer 会把好答案换成不相干的校园 FAQ。
                retry_ok = False
                try:
                    retry_comp = self._compose(context)  # 不再 emit，避免思考过程重复
                    retry_valid, retry_errors = validate_composition(retry_comp, context)
                    if retry_valid:
                        composition = retry_comp
                        composer_used = self.composer.name
                        retry_ok = True
                        warning = warning + "|retry_ok"
                        if composition.get("_warnings"):
                            warning = ("composer_warning:" + ",".join(composition["_warnings"])
                                       + "|retry_after:" + warning[:200])
                    else:
                        warning = warning + "|retry_failed:" + ",".join(retry_errors)[:200]
                except Exception as exc2:
                    warning = warning + "|retry_exc:" + type(exc2).__name__ + ":" + str(exc2)[:160]
                if not retry_ok:
                    composition = self.fallback.generate(context)
                    composer_used = self.fallback.name
            elif composition.get("_warnings"):
                warning = "composer_warning:" + ",".join(composition["_warnings"])
        except ModelRefusal:
            # 模型内容安全审核拦截（finish_reason=content_filter / 400 Content Exists Risk）
            safety_blocked = True
            warning = "model_content_filter"
            composition = _safety_refusal_composition()
            composer_used = "safety_gate"
        except Exception as exc:
            # 必须记下异常类型与摘要：否则降级原因（JSON 解析失败 / 超时 / 鉴权）
            # 完全不可见，排查只能靠猜（2026-09-11 教训：25% 回答降级却查不出原因）
            warning = "model_provider_unavailable_fallback_used:" + type(exc).__name__ + ":" + str(exc)[:160]
            # 2026-12-18：先自动重试一次，仍失败才落抽取式
            try:
                retry_comp = self._compose(context)
                retry_valid, retry_errors = validate_composition(retry_comp, context)
                if retry_valid:
                    composition = retry_comp
                    composer_used = self.composer.name
                    warning = warning + "|retry_ok"
                else:
                    composition = self.fallback.generate(context)
                    composer_used = self.fallback.name
                    warning = warning + "|retry_failed:" + ",".join(retry_errors)[:160]
            except Exception:
                composition = self.fallback.generate(context)
                composer_used = self.fallback.name
                warning = warning + "|retry_exc"

        # ---- 软 judgment 解析（意图声明不是判决，缺失用启发式兜底） ----
        judgment = str(composition.get("judgment") or "").strip().lower()
        if judgment not in {"answer", "refuse", "need_web"}:
            answer_text = str(composition.get("answer", ""))
            if _looks_like_refusal(answer_text) or (not composition.get("citations") and not composition.get("claims")):
                judgment = "refuse"
            else:
                judgment = "answer"
        web_needed = bool(composition.get("web_search_needed")) or judgment == "need_web"
        # v1.7 实时信息兜底：LLM 判 refuse 但 query 命中实时词 → 强制尝试联网，
        # 避免"三亚天气"这类实时问题被拒答（prompt 已引导，此处兜底）。
        # 校历/作息/安排类固定文件除外（本地有内容，联网反而得到不适用信息）。
        if (
            not web_needed and judgment == "refuse" and not safety_blocked
            and any(term in query for term in REALTIME_TERMS)
            and not any(term in query for term in SCHEDULE_TERMS)
        ):
            web_needed = True
        citations = [str(item) for item in composition.get("citations", [])]
        citation_metadata = build_citation_metadata(context)
        visual_evidence = build_visual_evidence(retrieval)

        # ---- 2026-12：DeepSeek 原生联网工具（优先于旧的博查链路）----
        # 模型自主决定搜什么、是否打开网页、页内查找、阅读链接（thinking 开 = 深度思考搜索）。
        if web_needed and not web_tried and not safety_blocked and deepseek_web_settings().get("enabled"):
            web_answer = self._deepseek_web_answer(
                session_id, query, retrieval_query, retrieval, context, history, emit=emit
            )
            if web_answer is not None:
                return web_answer

        # ---- web_search_needed：博查 → 结果作为 W 证据喂回 LLM 二次生成 ----
        if web_needed and not web_tried:
            web_results, search_tier_used, search_query_used = _search_web_results(query)
            web_tried = True
            if web_results:
                web_evidence = []
                for index, item in enumerate(web_results, start=1):
                    snippet = str(item.get("snippet") or item.get("title") or "")
                    web_evidence.append({
                        "evidence_id": f"W{index}",
                        "title": str(item.get("title") or "联网结果"),
                        "chunk_type": "web_search",
                        "authority_tier": "web_search",
                        "assertion_policy": None,
                        "page_number": None,
                        "heading_path": None,
                        "source_url": item.get("link"),
                        "file_path": None,
                        "media_type": "link",
                        "image_thumb": None,
                        "published_at": None,
                        "effective_from": None,
                        "uploaded_at": None,
                        "date_status": "unverified",
                        "student_level": None,
                        "uncertainty": ["联网搜索结果未经学校官方核实"],
                        "text": snippet,
                        "retrieval_origin": "web_search",
                        "web_source_kind": "web_search",
                        "fetched_at": None,
                        "evidence_coverage": None,
                        "score": None,
                        "concept_coverage": None,
                    })
                web_context = dict(context)
                web_context["evidence"] = web_evidence
                web_context["query"] = query
                web_context["response_mode"] = "web_supported"
                web_context["model_contract_version"] = "campus-grounding-v5-free-answer-web"
                source = "web_search"
                try:
                    web_composition = self._compose(web_context, emit)
                    valid, errors = validate_composition(web_composition, web_context)
                    if valid:
                        composition = web_composition
                        composer_used = self.composer.name
                        if web_composition.get("_warnings"):
                            warning = "composer_warning:" + ",".join(web_composition["_warnings"])
                    else:
                        warning = "model_output_failed_grounding_validation:" + ",".join(errors)
                        composition, citations, citation_metadata = _build_web_citation_payload(query, web_results)
                except Exception as exc:
                    warning = "model_provider_unavailable_fallback_used:" + type(exc).__name__ + ":" + str(exc)[:160]
                    composition, citations, citation_metadata = _build_web_citation_payload(query, web_results)
                citations = [str(item) for item in composition.get("citations", [])]
                citation_metadata = build_citation_metadata(web_context) if citations else citation_metadata
            else:
                # 联网失败（配额/网络/无结果）：必须回落拒答语义，不得标 answered=True。
                # 在 LLM 原文后追加联网失败说明，语义标记为 refusal + answerable=false。
                warning = "web_search_unavailable:" + (search_query_used or query)
                original = str(composition.get("answer", ""))
                composition["answer"] = (
                    original.rstrip() +
                    "\n\n（已尝试联网搜索最新信息，但暂时无法获取，以上仅为本地材料判断，仅供参考。）"
                )
                judgment = "refuse"
                source = "refusal"

        # ---- 语义决策：refuse → 拒答；web_search → 非官方仅供参考；其余 → 正常答 ----
        answered = True
        if source == "web_search":
            # 联网路径沿用现状语义：answerable=false（非官方，仅供参考）
            answered = False
            judgment = "need_web"
        elif judgment == "refuse":
            answered = False
            source = "refusal"

        # ── 2026-12 拒答分级（confidence / answer_status / refusal_kind）──
        confidence = normalize_confidence(composition.get("confidence"))
        uncertain = normalize_uncertain(composition.get("uncertain"))
        if judgment == "refuse":
            confidence = confidence or "low"
            answer_status = "refused"
        elif source == "web_search":
            answer_status = "web"
        elif confidence == "low":
            answer_status = "partial"
        else:
            answer_status = "answered"
        refusal_kind = None
        if answer_status == "refused":
            refusal_kind = str(composition.get("refusal_kind") or "").strip() or (
                "safety" if safety_blocked else ("insufficient_evidence" if evidence else "no_evidence")
            )
        suggestions = suggestions_from_context(context) if answer_status in {"refused", "partial"} else []
        reasoning = str(composition.get("_reasoning") or "")
        reasoning_ms = composition.get("_reasoning_ms")

        self.sessions.append(session_id, query, str(composition["answer"]), citations)
        _append_dialog_log(
            session_id, "ai", str(composition["answer"]),
            {"source": source, "answerable": answered, "composer": composer_used, "judgment": judgment,
             "confidence": confidence, "answer_status": answer_status,
             # 2026-12-18：把降级/重试原因一并落盘，排查「答非所问」不用再猜
             "composer_warning": warning},
        )
        return {
            "session_id": session_id,
            "query": query,
            "retrieval_query": retrieval_query,
            "answer": composition["answer"],
            "answerable": answered,
            "unknown": not answered,
            "answerability": retrieval["answerability"],
            "insufficient_reason": retrieval.get("insufficient_reason"),
            "citations": citations,
            "citation_metadata": citation_metadata,
            "visual_evidence": visual_evidence,
            "claims": composition.get("claims", []),
            "unresolved": composition.get("unresolved", []),
            "actions": _clean_actions(composition.get("actions")),
            "composer": composer_used,
            "composer_warning": warning,
            "evidence": context["evidence"] if answered else [],
            "conversation_turns": len(history) // 2 + 1,
            "source": source,
            "search_results": web_results,
            "search_tier_used": search_tier_used,
            "web_search_query": search_query_used,
            "judgment": judgment,
            # ── 2026-12 新增：思维链 / 置信度 / 拒答分级 / 下一步建议 ──
            "reasoning": reasoning,
            "reasoning_ms": reasoning_ms,
            "answer_status": answer_status,
            "confidence": confidence,
            "uncertain": uncertain,
            "refusal_kind": refusal_kind,
            "suggestions": suggestions,
            "title": str(composition.get("_title") or ""),
            # 2026-12-18 dev20：导航卡（百度地图 / 摆渡车 / 打车）；非导航问题为 None
            "navigation": _build_navigation_payload(composition, query, preview=context.get("navigation_preview")),
        }

    def _deepseek_web_answer(
        self,
        session_id: str,
        query: str,
        retrieval_query: str,
        retrieval: Dict[str, object],
        context: Dict[str, object],
        history: List[Dict[str, object]],
        emit=None,
    ) -> Optional[Dict[str, object]]:
        """DeepSeek 原生联网工具（deepseek_web_search / deepseek_read_url）问答。

        这是取代 BoCha 的新联网链路：检索 / 打开网页 / 阅读链接都在服务端由模型
        自主完成（thinking 开 = 深度思考搜索）。返回完整聊天响应；失败返回 None
        让调用方回落到原有拒答逻辑。
        """
        _safe_emit(emit, "phase", {"phase": "web"})
        try:
            # 2026-12-18：带当前网页线索（page_context）一起联网，才能回答「这页啥意思」类问题
            page_ctx = context.get("page_context") if isinstance(context, dict) else None
            result = build_web_answer(query, emit=emit, page_context=page_ctx)
        except WebToolRefusal:
            composition = _safety_refusal_composition()
            self.sessions.append(session_id, query, str(composition["answer"]), [])
            _append_dialog_log(session_id, "ai", str(composition["answer"]),
                               {"source": "refusal", "answerable": False, "composer": "safety_gate"})
            return {
                "session_id": session_id, "query": query, "retrieval_query": retrieval_query,
                "answer": composition["answer"], "answerable": False, "unknown": True,
                "answerability": retrieval.get("answerability"),
                "insufficient_reason": retrieval.get("insufficient_reason"),
                "citations": [], "citation_metadata": {}, "visual_evidence": build_visual_evidence(retrieval),
                "claims": [], "unresolved": composition["unresolved"],
                "composer": "safety_gate", "composer_warning": None, "evidence": [],
                "conversation_turns": len(history) // 2 + 1, "source": "refusal",
                "search_results": None, "search_tier_used": None, "web_search_query": None,
                "judgment": "refuse", "reasoning": "", "reasoning_ms": 0,
                "answer_status": "refused", "confidence": "low", "uncertain": [],
                "refusal_kind": "safety", "suggestions": suggestions_from_context(context),
                "title": "",
            }
        except Exception:
            return None

        answer = str(result.get("answer") or "").strip()
        if not answer:
            return None

        sources = result.get("sources") or []
        search_results: List[Dict[str, object]] = []
        citation_metadata: Dict[str, object] = {}
        for index, src in enumerate(sources, start=1):
            url = str(src.get("url") or "")
            search_results.append({
                "title": src.get("title") or url,
                "link": url,
                "url": url,
                "snippet": src.get("snippet") or "",
                "site_tier": _site_tier(url),
                "site_name": src.get("site_name") or "",
                "published_at": src.get("published_at") or "",
            })
            citation_metadata[f"W{index}"] = {
                "evidence_id": f"W{index}", "title": src.get("title") or url,
                "file_path": None, "type": "link", "image_thumb": None,
                "url": url, "page": None, "authority": "web_search",
                "assertion_policy": None, "chunk_type": "web_search",
                "excerpt": str(src.get("snippet") or "")[:300],
            }
        citations = [str(c) for c in (result.get("citations") or [])]
        reasoning = str(result.get("reasoning") or "")
        elapsed = int(result.get("elapsed_ms") or 0)

        self.sessions.append(session_id, query, answer, citations)
        _append_dialog_log(
            session_id, "ai", answer,
            {"source": "web_search", "answerable": False, "composer": self.composer.name,
             "judgment": "need_web", "tool": "deepseek_web_search"},
        )
        return {
            "session_id": session_id,
            "query": query,
            "retrieval_query": retrieval_query,
            "answer": answer,
            "answerable": False,
            "unknown": True,
            "answerability": retrieval.get("answerability"),
            "insufficient_reason": retrieval.get("insufficient_reason"),
            "citations": citations,
            "citation_metadata": citation_metadata,
            "visual_evidence": build_visual_evidence(retrieval),
            "claims": [],
            "unresolved": ["联网检索结果未经学校官方核实，仅供参考；以学校最新通知为准"],
            "composer": self.composer.name,
            "composer_warning": None,
            "evidence": [],
            "conversation_turns": len(history) // 2 + 1,
            "source": "web_search",
            "search_results": search_results,
            "search_tier_used": "deepseek_web_search",
            "web_search_query": query,
            "judgment": "need_web",
            "reasoning": reasoning,
            "reasoning_ms": elapsed,
            "answer_status": "web",
            "confidence": None,
            "uncertain": [],
            "refusal_kind": None,
            "suggestions": [],
            "title": str(result.get("title") or ""),
        }

    def reset(self, session_id: str) -> None:
        self.sessions.reset(session_id)

    def status(self) -> Dict[str, object]:
        return dict(self.provider_status)
