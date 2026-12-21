"""浏览器插件上报的「当前页面上下文」规范化（v2，2026-12-17；dev1 加 html/elements）。

契约（前端 / 插件 → POST /api/chat | /api/chat/stream 的可选字段）::

    "page_context": {
        "url": "https://menu.courses.cuc.edu.cn/...",
        "title": "畅课 - 我的课程",
        "text": "页面可见文本（innerText，截断）",
        "html": "清洗过的 DOM 快照（outerHTML，去掉 script/style、去掉 input 的 value，截断）",
        "elements": [{"tag":"a","text":"进入课程","href":"/course/1"}, ...],
        "selection": "用户选中的文字（可选）",
        "is_login": false
    }

为什么有 html/elements（2026-12-17 dev1 用户反馈「直接抓 html 更实在」）：
  单靠 innerText 只有「看得见的字」，拿不到链接目标 href、按钮的 aria-label、
  输入框的 placeholder / name / type 等结构信息 → 指引只能说「点页面上那个按钮」。
  插件现在直接读 DOM：给一份去脚本的 HTML 快照 + 一份链接/按钮/表单字段清单。

安全约定（插件侧必须遵守，后端只做兜底截断）：
  - `text` / `html` / `elements` 都**绝不包含** input / textarea / password 里用户填的值
    （插件的清洗函数会删掉 input 的 value 属性）；
  - 检测到登录表单（input[type=password]）时 `is_login=true`，此时**不要发送 text / html / elements**，
    只给 url/title（我们照样会提示用户：登录页不采集任何个人信息）。
  - 服务器不把 page_context 写进对话日志正文以外的地方（不落盘原始页面文件）。
"""
from __future__ import annotations

from typing import Dict, List, Optional

# 2026-12-18 dev9：长上下文 —— 模型侧上下文够大（DeepSeek flash 128K 级），把聊天页面上限提上来：
# 原来 text 6000 / html 12000 / elements 200 太保守（长课件/长页面会被截断）。
PAGE_TEXT_MAX = 20000
PAGE_SELECTION_MAX = 4000
PAGE_URL_MAX = 800
PAGE_TITLE_MAX = 300
PAGE_HTML_MAX = 24000
PAGE_ELEMENTS_MAX = 300
PAGE_ELEMENT_FIELD_MAX = 300
# 2026-12-18 dev8：page_context.screenshot = 当前可见画面截图（data:image/<mime>;base64,...）。
# 畅课 PDF / 课件是 canvas 渲染，DOM 里没文字 → 要看懂「这页 PPT」必须靠截图。
PAGE_SCREENSHOT_MAX = 3_000_000
_SCREENSHOT_PREFIXES = ("data:image/jpeg;base64,", "data:image/jpg;base64,",
                        "data:image/png;base64,", "data:image/webp;base64,")
# 2026-12-18 dev16：page_context.pdf = 扩展自动抓取的页面内嵌 PDF 全文（整份，不是当前一页）。
# 扩展在发送前把 /api/doc/pdf 解析出的 text 挂到 page_context.pdf = {name,pages,chars,text}。
PAGE_PDF_TEXT_MAX = 40000
PAGE_PDF_NAME_MAX = 200


def _clean_screenshot(raw: object, login: bool, max_len: int = PAGE_SCREENSHOT_MAX) -> str:
    if login:
        return ""
    s = str(raw or "").strip()
    if not s or len(s) > max_len:
        return ""
    if not s.startswith(_SCREENSHOT_PREFIXES):
        return ""
    return s


def _clean_elements(raw: object, limit: int = PAGE_ELEMENTS_MAX) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw, list):
        return out
    for item in raw[:limit]:
        if not isinstance(item, dict):
            continue
        cleaned: Dict[str, str] = {}
        for key in ("tag", "type", "text", "href", "placeholder", "name", "aria", "id", "role"):
            value = item.get(key)
            if value is None:
                continue
            s = str(value).strip()
            if s:
                cleaned[key] = s[:PAGE_ELEMENT_FIELD_MAX]
        if cleaned.get("text") or cleaned.get("placeholder") or cleaned.get("href") or cleaned.get("name"):
            out.append(cleaned)
    return out


def normalize_page_context(
    raw: object,
    *,
    text_max: int = PAGE_TEXT_MAX,
    selection_max: int = PAGE_SELECTION_MAX,
    html_max: int = PAGE_HTML_MAX,
    elements_max: int = PAGE_ELEMENTS_MAX,
) -> Optional[Dict[str, object]]:
    """把客户端上报的 page_context 截断/规整；不像 page_context 就返回 None。

    `text_max` 等关键字参数供 /api/extract/deadlines 使用更大的上限（长待办页 / 长表格），
    /api/chat 仍用默认 6000 字 / 12000 html / 200 elements。
    """
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()[:PAGE_URL_MAX]
    title = str(raw.get("title") or "").strip()[:PAGE_TITLE_MAX]
    # 2026-12-18 dev20：页面 favicon（对话列表里用来区分来源页面；没有就留空，前端再兜底）
    favicon = str(raw.get("favicon") or "").strip()[:600]
    if favicon and not favicon.startswith(("http://", "https://", "data:image/")):
        favicon = ""
    text = str(raw.get("text") or "")[:text_max]
    selection = str(raw.get("selection") or "")[:selection_max]
    is_login = bool(raw.get("is_login")) or bool(raw.get("login_page"))
    if is_login:
        # 登录页：防御性再清一次（插件侧已强制不发送；后端也绝不带上任何页面文字）
        text = ""
        selection = ""
    html = "" if is_login else str(raw.get("html") or "")[:html_max]
    elements = [] if is_login else _clean_elements(raw.get("elements"), limit=elements_max)
    screenshot = _clean_screenshot(raw.get("screenshot"), is_login)
    # 2026-12-18 dev16：页面内嵌 PDF 的全文（扩展自动抓取，页面禁用下载也能拿到）
    pdf_out: Optional[Dict[str, object]] = None
    raw_pdf = raw.get("pdf")
    if not is_login and isinstance(raw_pdf, dict):
        pdf_text = str(raw_pdf.get("text") or "").strip()[:PAGE_PDF_TEXT_MAX]
        if pdf_text:
            try:
                pdf_pages = int(raw_pdf.get("pages") or 0)
            except Exception:  # noqa: BLE001
                pdf_pages = 0
            pdf_out = {
                "name": str(raw_pdf.get("name") or "")[:PAGE_PDF_NAME_MAX],
                "pages": pdf_pages,
                "chars": len(pdf_text),
                "text": pdf_text,
            }
    if not (url or title or text or selection or html or elements or screenshot or pdf_out):
        return None
    out: Dict[str, object] = {
        "url": url,
        "title": title,
        "text": text,
        "selection": selection,
        "is_login": is_login,
    }
    if html:
        out["html"] = html
    if elements:
        out["elements"] = elements
    if screenshot:
        out["screenshot"] = screenshot
    if pdf_out:
        out["pdf"] = pdf_out
    if favicon and not is_login:
        out["favicon"] = favicon
    return out


def page_context_digest(ctx: Optional[Dict[str, object]]) -> str:
    """给日志用的一行摘要（不含页面正文 / 截图）。"""
    if not ctx:
        return ""
    pdf = ctx.get("pdf") if isinstance(ctx.get("pdf"), dict) else {}
    return "page_context:url=%s|title=%s|text_len=%s|html_len=%s|elements=%s|shot_len=%s|pdf_len=%s|login=%s" % (
        str(ctx.get("url") or "")[:200],
        str(ctx.get("title") or "")[:120],
        len(str(ctx.get("text") or "")),
        len(str(ctx.get("html") or "")),
        len(ctx.get("elements") or []),
        len(str(ctx.get("screenshot") or "")),
        len(str(pdf.get("text") or "")),
        bool(ctx.get("is_login")),
    )
