import re
from typing import Dict, List, Optional, Tuple

from .answer_planning import build_answer_plan
from .config import load_glossary


# ══════════════════════════════════════════════════════════════════════
#  时间冲突消解（2026-09-11）：材料之间结论冲突时，必须优先采用最新的
# ══════════════════════════════════════════════════════════════════════
# 背景：知识库里的元信息日期很稀疏（实测 effective_from/academic_year 全空，
# published_at 只有 7/48），但**正文里常写着"2026年8月版""2026-2027学年"**。
# 模型擅长判断语义冲突，却不擅长从一堆零散字段里推断谁更新——所以这里把
# 时间坐标统一成可比较的 key，显式排出新→旧顺序，并提示同主题的跨期材料。
_FULL_DATE = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_MONTH_VERSION = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月")
_ACADEMIC_YEAR = re.compile(r"(20\d{2})\s*[-—~至]\s*(20\d{2})\s*学年")
# 这些标签是"类型/年份"而非主题，不能用来判断两份材料在讲同一件事
_GENERIC_TAGS = {
    "PDF", "Word", "Excel", "图片", "文档模板", "官方文件", "指南", "服务手册",
    "新生", "年度", "生活服务", "海南学院", "校级", "2026", "2025", "2024", "2023",
}


def _content_recency(text: str) -> Optional[Tuple[str, str]]:
    """从正文找"这份材料描述的是什么时候的状态"，返回 (key, label)。

    key 形如 ``2026-08`` 可直接字符串比较；找不到返回 None。
    只认明确的日期/年月/学年标记，**不把"2026级"这类年级当日期**。
    """
    sample = (str(text) or "")[:1500]
    best: Optional[Tuple[str, str]] = None

    def _keep(key: str, label: str) -> None:
        nonlocal best
        if best is None or key > best[0]:
            best = (key, label)

    for match in _FULL_DATE.finditer(sample):
        _keep(f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}", match.group(0).strip())
    for match in _MONTH_VERSION.finditer(sample):
        _keep(f"{int(match.group(1)):04d}-{int(match.group(2)):02d}", match.group(0).strip())
    for match in _ACADEMIC_YEAR.finditer(sample):
        _keep(f"{int(match.group(1)):04d}-09", match.group(0).strip())   # 学年按 9 月起算
    return best


def evidence_recency(item: Dict[str, object]) -> Dict[str, str]:
    """一条证据的时间坐标。

    优先级：published_at（文档自带日期）> 标题或正文里的年月/学年标记 > uploaded_at。
    ⚠️ **标题必须一起扫**：版本标记经常只在文件名里，例如
    ``试验区线路图-2026年8月版.pdf``、``中国传媒大学2026-2027学年校历.png``；
    只看正文会漏掉这些，导致新旧排序为空、机制形同虚设（2026-09-11 踩过）。
    """
    published = str(item.get("published_at") or "").strip()
    if published:
        return {"key": published[:7], "label": published, "basis": "published_at"}
    found = _content_recency(f"{item.get('title') or ''} {item.get('text') or ''}")
    if found:
        return {"key": found[0], "label": found[1], "basis": "content"}
    uploaded = str(item.get("uploaded_at") or "").strip()
    if uploaded:
        return {"key": uploaded[:7], "label": uploaded, "basis": "uploaded_at"}
    return {"key": "", "label": "", "basis": "none"}


def _month_gap(newer: str, older: str) -> int:
    """两个 ``YYYY-MM`` 相差几个月（无法解析返回 0）。"""
    def _parse(value: str) -> Optional[Tuple[int, int]]:
        match = re.match(r"^(\d{4})-(\d{1,2})", value or "")
        return (int(match.group(1)), int(match.group(2))) if match else None

    a, b = _parse(newer), _parse(older)
    if not a or not b:
        return 0
    return (a[0] * 12 + a[1]) - (b[0] * 12 + b[1])


def build_freshness(evidence: List[Dict[str, object]]) -> Dict[str, object]:
    """给每条证据标注时间坐标，并显式排出新→旧顺序（供模型消解时间冲突）。"""
    items: Dict[str, Dict[str, object]] = {}
    dated: List[Tuple[str, str]] = []
    for item in evidence:
        evidence_id = str(item.get("evidence_id") or "")
        if not evidence_id:
            continue
        recency = evidence_recency(item)
        items[evidence_id] = {
            "recency": recency["key"],
            "label": recency["label"],
            "basis": recency["basis"],
            "title": str(item.get("title") or ""),
        }
        if recency["key"]:
            dated.append((evidence_id, recency["key"]))
    dated.sort(key=lambda pair: pair[1], reverse=True)

    # 同主题（共享某个主题标签）但时期不同的材料：提示"可能有新旧冲突"
    by_tag: Dict[str, List[str]] = {}
    for item in evidence:
        evidence_id = str(item.get("evidence_id") or "")
        for tag in (item.get("tags") or []):
            tag = str(tag).strip()
            if not tag or tag in _GENERIC_TAGS or tag.isdigit():
                continue
            by_tag.setdefault(tag, []).append(evidence_id)
    groups: List[Dict[str, object]] = []
    for tag, ids in by_tag.items():
        if len(ids) < 2:
            continue
        keys = sorted(
            (str((items.get(i) or {}).get("recency") or "") for i in ids),
            reverse=True,
        )
        keys = [key for key in keys if key]
        if len(keys) < 2 or keys[0] == keys[-1]:
            continue
        ordered = sorted([i for i in ids if (items.get(i) or {}).get("recency")],
                         key=lambda i: str(items[i]["recency"]), reverse=True)
        groups.append({"topic": tag, "newest": ordered[0], "order": ordered})

    return {
        "rule": (
            "同一件事若出现互相冲突的结论，一律以 recency 最新（order 最靠前）的材料为准，"
            "并在回答里点明采用的版本/时期（如“按 2026 年 8 月版”）；必要时说明旧说法已不适用。"
        ),
        "order": [evidence_id for evidence_id, _ in dated],
        "newest": dated[0][0] if dated else None,
        "oldest": dated[-1][0] if dated else None,
        "items": items,
        "same_topic_groups": groups,
    }


def build_glossary_hint() -> str:
    """Compact campus-context hint for the LLM system prompt (v1.5).

    Injects every glossary term (rewrite=true or not) because generation does
    not dilute retrieval weights. The hint tells the model what a freshman
    means by colloquial words and defers to the materials on conflict. Empty
    when the glossary is missing/disabled, so prompts stay unchanged.
    """
    glossary = load_glossary()
    if not glossary:
        return ""
    parts = "；".join(
        f"{entry['term']}={entry['expansion']}" for entry in glossary
    )
    return (
        "【校园语境】用户口中的：" + parts + "。"
        "回答时按此语境理解，如与材料冲突以材料为准。"
    )


SYSTEM_RULES = [
    "Only use supplied evidence; do not rely on model memory.",
    "Cite evidence IDs in every factual paragraph.",
    "Label peer_experience as student experience, never as an official rule.",
    "Preserve uncertainty words such as likely, inferred, expected, and unknown.",
    "If official evidence is required but missing, say what must be confirmed and abstain.",
    "Respect cohort, major, campus, and effective-date applicability.",
    "Official web evidence may support school facts. Public web evidence must be labeled as a public reference and cannot be upgraded into an official school claim.",
    "Never present a historical arrival notice or a public-web recommendation as the current official requirement.",
]

GENERATABLE_MODES = {
    "supported",
    "supported_with_context",
    "supported_freshness_unverified",
    "mixed_sources_review_required",
    "experience_only",
    "web_supported",
    "public_web_supported",
    "web_supported_mixed",
    "supported_with_unresolved_wording",
    "supported_with_unresolved_exclusivity",
}


def build_context_packet(
    retrieval: Dict[str, object], conversation_history: Optional[List[Dict[str, object]]] = None
) -> Dict[str, object]:
    status = str(retrieval.get("answerability", "insufficient"))
    # v1.7 生成链路改造：can_generate 从"五重硬阈值判决"降级为软信号——
    # 只要检索到候选就允许 LLM 自主判断（有结果=可尝试生成），不再阻塞生成。
    # 旧链路（LLM_FREE_ANSWER=0）需要 can_generate 严格语义，因此这里用
    # evidence_signal 表达软信号，can_generate 保留为兼容字段（有候选即 True）。
    evidence_signal = bool(retrieval.get("results"))
    can_generate = evidence_signal
    evidence: List[Dict[str, object]] = []
    for index, result in enumerate(retrieval.get("results", []), start=1):
        evidence.append({
            "evidence_id": f"S{index}",
            "title": result["title"],
            "chunk_type": result.get("chunk_type", "document"),
            "authority_tier": result["authority_tier"],
            "assertion_policy": result["assertion_policy"],
            "page_number": result["page_number"],
            "heading_path": result["heading_path"],
            "source_url": result["source_url"],
            "file_path": result.get("file_path"),
            "media_type": result.get("media_type"),
            "image_thumb": result.get("image_thumb"),
            "tags": result.get("tags") or [],
            "published_at": result["published_at"],
            "effective_from": result["effective_from"],
            "uploaded_at": result["uploaded_at"],
            "date_status": result["date_status"],
            "student_level": result["student_level"],
            "uncertainty": result["uncertainty"],
            "text": result["text"],
            "retrieval_origin": result.get("retrieval_origin", "local_knowledge"),
            "web_source_kind": result.get("web_source_kind"),
            "fetched_at": result.get("fetched_at"),
            "evidence_coverage": result.get("evidence_coverage"),
            # v1.7：检索元信息降级为"证据质量提示"供 LLM 参考，不再是判决依据。
            "score": result.get("score"),
            "concept_coverage": (result.get("score_explanation") or {}).get("concept_coverage"),
            "matched_terms": (result.get("score_explanation") or {}).get("matched_terms"),
        })
    answer_plan = build_answer_plan(str(retrieval.get("query", "")), status)
    web_search = retrieval.get("web_search") or {}
    answer_plan.update({
        "web_search_executed": bool(web_search.get("executed")),
        "web_search_provider": web_search.get("provider"),
        "web_search_status": web_search.get("status"),
        "web_search_routes": web_search.get("routes", []),
        "web_discovery_executed": bool((web_search.get("discovery") or {}).get("executed")),
        "web_discovery_provider": (web_search.get("discovery") or {}).get("provider"),
        "web_discovery_status": (web_search.get("discovery") or {}).get("status"),
    })
    glossary_hint = build_glossary_hint()
    return {
        "query": retrieval.get("query"),
        "conversation_history": (conversation_history or [])[-40:],  # dev20：长程对话，20 轮上下文（dev9 是 8 轮）
        "can_generate": can_generate,
        "evidence_signal": evidence_signal,
        "response_mode": status,
        "insufficient_reason": retrieval.get("insufficient_reason"),
        "system_rules": SYSTEM_RULES,
        "glossary_hint": glossary_hint,
        "answer_plan": answer_plan,
        "evidence": evidence,
        # 时间坐标 + 新旧顺序：材料结论冲突时供模型消解（2026-09-11）
        "freshness": build_freshness(evidence),
        # 视觉佐证通道（2026-09-11）：把命中图片的元信息一并给模型，
        # composer 会据此把原图作为 image_url 附在消息里（模型可直接看图）。
        # 这些图片本身仍不参与 answerability 判定。
        "visual_evidence": [
            {
                "evidence_id": f"V{index}",
                "title": item.get("title"),
                "file_path": item.get("file_path"),
                "media_type": item.get("media_type"),
                "authority_tier": item.get("authority_tier"),
                "assertion_policy": item.get("assertion_policy"),
                "note": item.get("text"),
            }
            for index, item in enumerate(retrieval.get("visual_evidence") or [], start=1)
            if isinstance(item, dict)
        ],
        "model_contract_version": "campus-grounding-v5-free-answer",
    }


def build_citation_metadata(context_packet: Dict[str, object]) -> Dict[str, object]:
    """Build the {S1: {title, file_path, type, image_thumb, url, page, authority, ...}}
    map that the frontend renders as source cards."""
    metadata: Dict[str, object] = {}
    for item in context_packet.get("evidence", []):
        evidence_id = str(item.get("evidence_id"))
        metadata[evidence_id] = {
            "evidence_id": evidence_id,
            "title": item.get("title"),
            "file_path": item.get("file_path"),
            "type": item.get("media_type"),
            "image_thumb": item.get("image_thumb"),
            "url": item.get("source_url") if item.get("media_type") == "link" else None,
            "page": item.get("page_number"),
            "authority": item.get("authority_tier"),
            "assertion_policy": item.get("assertion_policy"),
            "chunk_type": item.get("chunk_type"),
            "excerpt": (str(item.get("text") or "")[:300]),
        }
    return metadata


def build_visual_evidence(retrieval: Dict[str, object]) -> List[Dict[str, object]]:
    """Build frontend-ready image/QR source cards from visual evidence.

    These are supplementary "related image" cards: they never make a query
    answerable (answerability is decided by textual evidence only) but the
    frontend renders them under "相关图片佐证" so users can look at the image.
    """
    cards: List[Dict[str, object]] = []
    for index, item in enumerate(retrieval.get("visual_evidence", []), start=1):
        cards.append({
            "evidence_id": f"V{index}",
            "title": item.get("title"),
            "file_path": item.get("file_path"),
            "type": item.get("media_type"),
            "image_thumb": item.get("image_thumb"),
            "url": item.get("source_url") if item.get("media_type") == "link" else None,
            "authority": item.get("authority_tier"),
            "assertion_policy": item.get("assertion_policy"),
            "chunk_type": item.get("chunk_type"),
            "excerpt": (str(item.get("text") or "")[:200]),
        })
    return cards
