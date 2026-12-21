import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Tuple
from urllib.parse import quote, urljoin

from .config import FILES_DIR, FILES_JSON, QA_DIR, QRCODES_DIR, QRCODES_JSON, SENIOR_DIR, SITE_ROOT
from .models import DocumentRecord
from .source_policy import classify_file, classify_link, faq_decision
from .vision import transcribe_image


def stable_id(prefix: str, value: str) -> str:
    return prefix + "-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _normalize_document_metadata(record: DocumentRecord) -> None:
    sample = (record.content or "")[:3000]
    if "学生手册" in record.title:
        record.published_at = None
        record.date_status = "mixed_compendium"
    spaced_date = re.compile(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
    dates = spaced_date.findall(sample)
    if dates and record.authority_tier in {"official_policy", "official_guidance"} and record.date_status != "mixed_compendium":
        year, month, day = dates[-1]
        record.published_at = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
        record.date_status = "document_date"
    elif record.authority_tier == "official_guidance" and record.date_status != "mixed_compendium":
        month_match = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月", (record.title + " " + sample[:800]))
        if month_match:
            record.published_at = f"{int(month_match.group(1)):04d}-{int(month_match.group(2)):02d}"
            record.date_status = "document_month"
    academic = re.search(r"(20\d{2})\s*[-—至]\s*(20\d{2})\s*学年", record.title + " " + sample[:1000])
    if academic:
        record.academic_year = f"{academic.group(1)}-{academic.group(2)}"
    title_and_sample = record.title + " " + sample[:1200]
    undergraduate_hits = len(re.findall(r"本科", title_and_sample))
    graduate_hits = len(re.findall(r"研究生", title_and_sample))
    if undergraduate_hits and undergraduate_hits >= graduate_hits:
        record.student_level = "undergraduate"
    elif graduate_hits:
        record.student_level = "graduate"
    elif "新生" in record.tags:
        record.student_level = "undergraduate"


def _extract_pdf(path: Path) -> Tuple[str, List[Dict[str, object]], str]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return "", [], "metadata_only_missing_pypdf"
    try:
        reader = PdfReader(str(path))
        pages = []
        for index, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append({"page_number": index, "text": text})
        content = "\n\n".join(str(page["text"]) for page in pages if page["text"])
        if not content:
            return "", pages, "ocr_required"
        return content, pages, "parsed"
    except Exception:
        return "", [], "parse_error"


def _extract_docx(path: Path) -> Tuple[str, str]:
    try:
        from docx import Document  # type: ignore
    except ImportError:
        return "", "metadata_only_missing_python_docx"
    try:
        doc = Document(str(path))
        text = "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
        return text, "parsed" if text else "empty"
    except Exception:
        return "", "parse_error"


def _extract_xlsx(path: Path, privacy_risk: str) -> Tuple[str, str]:
    if privacy_risk != "low":
        return "", "excluded_privacy_review"
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError:
        return "", "metadata_only_missing_openpyxl"
    try:
        book = load_workbook(str(path), read_only=True, data_only=True)
        lines: List[str] = []
        for sheet in book.worksheets:
            lines.append("工作表：" + sheet.title)
            for row in sheet.iter_rows(values_only=True):
                values = [str(value).strip() for value in row if value not in (None, "")]
                if values:
                    lines.append(" | ".join(values))
                if len(lines) >= 500:
                    break
        return "\n".join(lines), "parsed" if lines else "empty"
    except Exception:
        return "", "parse_error"


# ── HTML：标准库 HTMLParser，无需第三方依赖 ──
# 只取可见正文：跳过 script/style/head 等非正文标签；块级标签处补换行，避免正文粘成一整行。
# ⚠️ 空元素（meta/link/br/img…）没有闭合标签，绝不能参与「跳过计数」，
#    否则跳过深度永不归零、整篇正文被吃掉（2026-09-10 线上 体测介绍.html 踩过此坑）。
_HTML_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_HTML_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "svg", "head", "title", "iframe"})
# 宽松模式：畸形 HTML 若留下未闭合的 head/title，用这套更小的跳过集合兜底救回正文
_HTML_SKIP_TAGS_LENIENT = frozenset({"script", "style", "noscript", "template", "svg"})
_HTML_BLOCK_TAGS = frozenset({
    "p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "article", "table", "ul", "ol", "blockquote", "pre", "hr",
    "header", "footer", "nav", "main", "aside", "figure", "figcaption",
})


class _VisibleText(HTMLParser):
    """收集 HTML 可见文本；skip_tags 内的标签（含其嵌套）整体丢弃。"""

    def __init__(self, skip_tags: frozenset) -> None:
        super().__init__(convert_charrefs=True)
        self.skip_tags = skip_tags
        self.parts: List[str] = []
        self.skip_stack: List[str] = []

    def handle_starttag(self, tag: str, attrs: object) -> None:
        if tag in _HTML_VOID_TAGS:          # 空元素：至多贡献一个换行，不参与跳过计数
            if tag in _HTML_BLOCK_TAGS:
                self.parts.append("\n")
            return
        if tag in self.skip_tags:
            self.skip_stack.append(tag)
        elif tag in _HTML_BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: object) -> None:
        if tag in _HTML_BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.skip_tags:
            if tag in self.skip_stack:      # 容错：即使标签错配也能正确退出跳过状态
                while self.skip_stack:
                    if self.skip_stack.pop() == tag:
                        break
        elif tag in _HTML_BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip_stack:
            self.parts.append(data)


def _html_text(raw: str, skip_tags: frozenset) -> str:
    parser = _VisibleText(skip_tags)
    parser.feed(raw)
    parser.close()
    # 逐行压缩空白并丢掉空行（块边界已在 parts 里用 \n 表达）
    lines = [" ".join(line.split()) for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _extract_html(path: Path) -> Tuple[str, str]:
    """把上传的 .html 页面转成可检索正文（去标签 + 压缩空白）。"""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "", "parse_error"
    try:
        content = _html_text(raw, _HTML_SKIP_TAGS)
        if not content:
            # 兜底：严格模式一无所获时放宽跳过集合，避免畸形 HTML 整篇丢失
            content = _html_text(raw, _HTML_SKIP_TAGS_LENIENT)
    except Exception:
        return "", "parse_error"
    if not content:
        return "", "empty"
    return content, "parsed"


def parse_qa_markdown(markdown: str) -> List[Dict[str, str]]:
    """Parse Q&A markdown into question/answer units.

    Supports both layouts used by the corpus:
    - qa/ 目录：``## Q1: 问题`` + 正文回答（category 默认 General）
    - 站点根目录「新生问答整理.md」：``## 分类`` + ``### 问句`` + 正文回答
    """
    units: List[Dict[str, str]] = []
    question = ""
    answer_lines: List[str] = []
    category = "General"

    def flush() -> None:
        nonlocal answer_lines
        if question:
            units.append({"category": category, "question": question, "answer": "\n".join(answer_lines).strip()})
        answer_lines = []

    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if line.startswith("### "):
            # 根目录格式：### 问句 是问题；若上一个 ## 行后面没有任何正文，
            # 说明它只是分类标题（把它的文本提升为 category，不当作问题）。
            if question and not answer_lines:
                category = question
            else:
                flush()
            question = re.sub(r"^###\s+", "", line).strip()
        elif line.startswith("## "):
            flush()
            question = re.sub(r"^##\s+", "", line).strip()
        elif question and line not in {"---", ""}:
            answer_lines.append(line)
    flush()
    return units


_EASTER_EGG_FILENAME_MARKERS = ("joke", "彩蛋", "段子", "冷笑话")

# 站点根目录下的高价值问答语料（v1.3）：与 qa/ 目录格式一致，一并入库。
ROOT_FAQ_FILENAME = "新生问答整理.md"


def _is_easter_egg_md(path: Path) -> bool:
    """True for joke/easter-egg markdown that must never enter the index.

    Detects by filename (joke/彩蛋/段子/冷笑话) or by an explicit hint in the
    document title/description (first lines). Kept deliberately broad so a
    qa/joke.md or qa/新生问答_段子版（彩蛋）.md can never be retrieved.
    """
    name = (path.stem or "").lower()
    if any(marker in name for marker in _EASTER_EGG_FILENAME_MARKERS):
        return True
    try:
        head = path.read_text(encoding="utf-8")[:600]
    except OSError:
        return False
    lowered = head.lower()
    return any(marker in lowered for marker in ("彩蛋", "冷笑话", "段子"))


def _site_root_faq_files() -> List[Path]:
    """Q&A markdown files at the site root that share the qa/ format.

    v1.3: only the explicitly curated 「新生问答整理.md」 is included. Easter-egg
    files (新生问答_段子版（彩蛋）.md …) are excluded by the shared
    ``_is_easter_egg_md`` filter, so joke content never enters the index.
    """
    candidate = SITE_ROOT / ROOT_FAQ_FILENAME
    if candidate.is_file() and not _is_easter_egg_md(candidate):
        return [candidate]
    return []


def faq_md_files(path: Path = QA_DIR) -> List[Path]:
    """All non-easter-egg markdown files under qa/ + the root FAQ md (sorted)."""
    files: List[Path] = []
    if path.is_dir():
        files.extend(p for p in path.glob("*.md") if not _is_easter_egg_md(p))
    elif path.is_file() and not _is_easter_egg_md(path):
        files.append(path)
    files.extend(_site_root_faq_files())
    return sorted(set(files))


def _dedupe_faq_units(units: List[Dict[str, str]]) -> List[Dict[str, str]]:
    """Drop FAQ units whose (question, answer) already appeared, keeping order.

    同一份问答语料在本站存在多个副本（``qa/新生常见问题.md``、``qa/新生问答整理.md``
    与站点根目录的 ``新生问答整理.md`` 内容一致），三份都会被 ``load_faq_units`` 读入。
    去重前实测 649 个分块里只有 428 个是唯一的 —— 重复证据会挤占检索名额、抬高
    词频权重，让真正相关的材料排不进来。**同问不同答**的条目会被保留（内容不同），
    只有逐字重复才丢弃。
    """
    seen: set = set()
    unique: List[Dict[str, str]] = []
    for unit in units:
        key = re.sub(
            r"\s+",
            " ",
            f"{unit.get('question') or ''}\x00{unit.get('answer') or ''}",
        ).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(unit)
    return unique


def load_faq_units(path: Path = QA_DIR) -> Tuple[str, List[Dict[str, str]]]:
    """Load Q&A markdown from the site's qa/ directory + root 「新生问答整理.md」.

    Easter-egg / joke files (joke.md, 段子版…) are excluded so joke content
    never enters the knowledge index nor the FAQ answer pool.
    """
    markdown_parts: List[str] = []
    units: List[Dict[str, str]] = []
    for md_file in faq_md_files(path):
        text = md_file.read_text(encoding="utf-8")
        markdown_parts.append(text)
        units.extend(parse_qa_markdown(text))
    return "\n\n".join(markdown_parts), _dedupe_faq_units(units)


def _relative_url(local_path: str) -> str:
    """Turn a site-root-relative local path into a serveable /path URL."""
    normalized = local_path.replace("\\", "/")
    if normalized.startswith("/"):
        return normalized
    return "/" + normalized


def _build_file_document(item: Dict[str, object]) -> DocumentRecord:
    title = str(item.get("name", "Untitled"))
    media_type = str(item.get("type", "unknown"))
    tags = list(item.get("tags", []))
    decision = classify_file(title, media_type, tags)
    relative = str(item.get("path", "")).replace("\\", "/")
    local = SITE_ROOT / relative
    source_url = urljoin("https://hic.zihuanana.top/", quote(relative, safe="/"))
    record = DocumentRecord(
        document_id=stable_id("doc", relative),
        title=title,
        source_url=source_url,
        local_path=relative,
        media_type=media_type,
        source_kind=decision.source_kind,
        authority_tier=decision.authority_tier,
        assertion_policy=decision.assertion_policy,
        issuer=decision.issuer,
        description=str(item.get("desc", "")),
        tags=tags,
        uploaded_at=item.get("uploadTime"),
        privacy_risk=decision.privacy_risk,
    )
    if local.is_file():
        record.checksum = sha256_file(local)
        if media_type == "pdf":
            record.content, record.pages, record.parse_status = _extract_pdf(local)
        elif media_type == "word":
            record.content, record.parse_status = _extract_docx(local)
        elif media_type == "excel":
            record.content, record.parse_status = _extract_xlsx(local, record.privacy_risk)
        elif media_type == "html":
            record.content, record.parse_status = _extract_html(local)
        elif media_type == "image":
            # 图片：优先让多模态模型直接读图转写成正文（2026-09-11 接入），
            # 使图片内容能被文字检索命中、也能被引用作答；
            # 转写不可用时退回旧行为（仅作可缩略的佐证、不可断言）。
            vision_text, vision_status = transcribe_image(local, title, record.description)
            if vision_status == "parsed" and vision_text:
                record.content = vision_text
                record.parse_status = "parsed"
                # 视觉读取成功 ≡ OCR 成功 → 由「不可断言」升级为可断言；
                # authority_tier 不动，可信层级仍由标题/标签决定。
                record.assertion_policy = "assert_if_current"
            else:
                record.parse_status = "ocr_required"
                record.content = f"{title}\n{record.description}".strip()
        else:
            record.parse_status = "metadata_only"
    else:
        record.parse_status = "not_downloaded"
    _normalize_document_metadata(record)
    return record


def _build_link_document(link: Dict[str, object]) -> DocumentRecord:
    title = str(link.get("title", "Untitled link"))
    url = str(link.get("url", ""))
    tags = list(link.get("tags", []))
    decision = classify_link(title, url, tags)
    return DocumentRecord(
        document_id=stable_id("link", url),
        title=title,
        source_url=url,
        local_path="",
        media_type="link",
        source_kind=decision.source_kind,
        authority_tier=decision.authority_tier,
        assertion_policy=decision.assertion_policy,
        issuer=decision.issuer,
        description=str(link.get("desc", "")),
        tags=tags,
        parse_status="resource_only",
        content=(title + "\n" + str(link.get("desc", ""))).strip(),
        student_level="undergraduate" if "新生" in tags or "选课" in tags else "all",
    )


def _build_qrcode_documents() -> List[DocumentRecord]:
    """QR codes become navigational resources whose images are thumbnailable
    evidence. Each entry is one document + a small descriptive chunk."""
    if not QRCODES_JSON.is_file():
        return []
    try:
        payload = json.loads(QRCODES_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    documents: List[DocumentRecord] = []
    for item in payload.get("items", []):
        if not item.get("visible", True):
            continue
        title = str(item.get("title", "二维码"))
        image = str(item.get("image", ""))
        category = str(item.get("category", ""))
        desc = str(item.get("desc", ""))
        local = SITE_ROOT / image.replace("\\", "/")
        record = DocumentRecord(
            document_id=stable_id("qr", image or title),
            title=title,
            source_url=_relative_url(image) if image else "",
            local_path=image,
            media_type="qr",
            source_kind="qr_resource",
            authority_tier="resource",
            assertion_policy="navigation_only",
            issuer="Student community",
            description=desc,
            tags=["二维码"] + ([category] if category else []),
            parse_status="resource_only",
            content=f"标题：{title}\n分类：{category}\n描述：{desc}".strip(),
            student_level="all",
        )
        if local.is_file():
            record.checksum = sha256_file(local)
        documents.append(record)
    return documents


def load_senior_faq_units() -> Tuple[str, List[Dict[str, str]]]:
    """Answered 师哥师姐问答（data/senior/questions.json）→ FAQ units。

    用户（师哥师姐）在答疑模块答过的问题直接进入知识库检索；
    按 question+answer 完全去重；category=师哥师姐答疑。
    """
    qf = SENIOR_DIR / "questions.json"
    if not qf.is_file():
        return "", []
    try:
        payload = json.loads(qf.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "", []
    units: List[Dict[str, str]] = []
    md_parts: List[str] = []
    seen = set()
    for q in payload.get("questions", []):
        if str(q.get("status", "")) != "answered" or not q.get("reply"):
            continue
        question = str(q.get("question", "")).strip()
        answer = str(q.get("reply", {}).get("text", "")).strip()
        if not question or not answer:
            continue
        if len(answer) < 5:   # 过滤随手答的"1"等短回复（2026-08-18）
            continue
        key = question + "||" + answer
        if key in seen:
            continue
        seen.add(key)
        units.append({"category": "师哥师姐答疑", "question": question, "answer": answer})
        md_parts.append(f"## {question}\n\n{answer}")
    return "\n\n".join(md_parts), units


def load_documents() -> Tuple[List[DocumentRecord], List[Dict[str, str]]]:
    """Load the full corpus from the site root: files + links + qrcodes + QA.

    Returns (documents, faq_units). Every path is relative to SITE_ROOT so the
    same build works on the local checkout and on the 宝塔 production server.
    """
    documents: List[DocumentRecord] = []

    # files.json manifest: files[] and links[]
    manifest_files: List[Dict[str, object]] = []
    manifest_links: List[Dict[str, object]] = []
    if FILES_JSON.is_file():
        try:
            manifest = json.loads(FILES_JSON.read_text(encoding="utf-8"))
            manifest_files = manifest.get("files", [])
            manifest_links = manifest.get("links", [])
        except (OSError, json.JSONDecodeError):
            manifest_files, manifest_links = [], []
    for item in manifest_files:
        documents.append(_build_file_document(item))
    for link in manifest_links:
        documents.append(_build_link_document(link))

    # qrcodes.json → QR entries with thumbnailable images
    documents.extend(_build_qrcode_documents())

    # qa/ directory → FAQ units (Q&A markdown)
    markdown, faq_units = load_faq_units()
    # 师哥师姐已回答问答 → 并入 FAQ（用户答过的问题自动进入知识库，2026-08-18）
    senior_md, senior_units = load_senior_faq_units()
    if senior_units:
        # 答疑条目排在最前（优先级最高）；同样去掉与语料逐字重复的条目
        faq_units = _dedupe_faq_units(senior_units + faq_units)
        markdown = (markdown + "\n\n" + senior_md).strip()
    faq = faq_decision()
    if faq_units:
        # Point the FAQ document at a real servable markdown file so citation
        # file_path opens instead of 404ing on the aggregate "qa" directory
        # path. Prefer the root 「新生问答整理.md」 (richest content, served via
        # /corpus/ by server.py); otherwise fall back to the first qa/ file
        # (server.py maps /qa/ → QA_DIR).
        root_faq_files = _site_root_faq_files()
        qa_files = faq_md_files()
        faq_file_path = ""
        if root_faq_files:
            try:
                faq_file_path = f"corpus/{root_faq_files[0].name}"
            except (ValueError, OSError):
                faq_file_path = f"corpus/{ROOT_FAQ_FILENAME}"
        elif qa_files:
            try:
                faq_file_path = qa_files[0].resolve().relative_to(SITE_ROOT.resolve()).as_posix()
            except ValueError:
                faq_file_path = "qa/" + qa_files[0].name
        documents.append(DocumentRecord(
            document_id=stable_id("faq", "site-qa"),
            title="新生常见问题问答库",
            source_url="https://hic.zihuanana.top/#qa",
            local_path=faq_file_path or "qa",
            media_type="markdown",
            source_kind=faq.source_kind,
            authority_tier=faq.authority_tier,
            assertion_policy=faq.assertion_policy,
            issuer=faq.issuer,
            description="师哥师姐经验问答；非官方表述",
            tags=["新生", "Q&A", "学生经验"],
            cohort="2026",
            student_level="undergraduate",
            parse_status="parsed",
            content=markdown,
            checksum=hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
        ))
    return documents, faq_units
