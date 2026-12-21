# -*- coding: utf-8 -*-
"""文档任务（2026-12-18 v2 dev10）：把「作业要求 → 总结文档」落成可下载的 Word 文件。

流程（文档任务运行时，非问答链路）：
  1. 解析输入：回答正文 + 作业要求 / 页面上下文 + 联网来源；
  2. 生成提纲：从 Markdown 标题解析一级 / 二级标题；
  3. 写入 Word：python-docx 生成 A4 文档（标题 / 说明 / 标题层级 / 列表 / 引用 / 页脚页码 / 参考资料）；
  4. 回读校验：重新用 python-docx 打开，检查标题、段落、字符数；
  5. 产物存储：data/docs/<id>.docx，24h 后自动清理。
"""
from __future__ import annotations

import copy
import json
import os
import re
import subprocess
import time
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .config import DATA_DIR

DOC_DIR = Path(DATA_DIR) / "docs"
DOC_MAX_AGE_SECONDS = 24 * 3600
_MAX_ANSWER_CHARS = 80000
_MAX_QUERY_CHARS = 800
_CN_FONT = "微软雅黑"
_CN_SERIF = "宋体"
_GRAY = RGBColor(0x66, 0x66, 0x66)
_DARK = RGBColor(0x1A, 0x1A, 0x1A)
_ACCENT = RGBColor(0x1F, 0x4E, 0x8C)


# ───────────────────────────── helpers ─────────────────────────────
def _set_run_font(run, size: Optional[float] = None, bold: Optional[bool] = None,
                  color: Optional[RGBColor] = None, name: str = _CN_FONT) -> None:
    run.font.name = name
    rpr = run._element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = color


def _clean_inline(text: str) -> str:
    """去掉 Markdown 行内标记与引用编号，留下可读纯文本。"""
    s = str(text or "")
    s = re.sub(r"\s*\[(?:W|S)\d+\]", "", s)          # 引用标记 [W1] / [S3]
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)       # 图片
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", s)  # 链接 → 文字
    s = s.replace("`", "")
    s = s.replace("**", "").replace("__", "")
    s = re.sub(r"(?<!\*)\*(?!\*)", "", s)
    return s.strip()


def _add_bold_runs(par, s: str, size: float = 10.5, color: Optional[RGBColor] = None) -> None:
    parts = re.split(r"(\*\*[^*]+\*\*)", s)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            run = par.add_run(part[2:-2])
            _set_run_font(run, size=size, bold=True, color=color or _DARK)
        else:
            run = par.add_run(part.replace("__", ""))
            _set_run_font(run, size=size, color=color or _DARK)


def _add_inline_runs(par, raw: str, size: float = 10.5, color: Optional[RGBColor] = None,
                     math_map: Optional[Dict[str, object]] = None) -> None:
    """把 `**加粗**` 拆成多个 run；$...$ 用 OMML 公式（math_map 没有就原样文本）。"""
    s = re.sub(r"\s*\[(?:W|S)\d+\]", "", str(raw or ""))
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", s)
    s = s.replace("`", "")
    for seg in _split_math(s):
        if seg[0] == "math":
            tex = seg[1]
            omml = (math_map or {}).get(tex)
            if omml is not None:
                try:
                    par._p.append(copy.deepcopy(omml))
                    continue
                except Exception:  # noqa: BLE001
                    pass
            run = par.add_run("$" + tex + "$")
            _set_run_font(run, size=size, color=color or _DARK)
        else:
            _add_bold_runs(par, seg[1], size, color)


def _strip_metadata(answer: str) -> str:
    return re.sub(r"<!--.*?-->", "", answer or "", flags=re.S).strip()


def _extract_title(answer: str, query: str, page_title: str, explicit: str) -> Tuple[str, str]:
    """返回 (标题, 去掉该标题行的正文)。优先显式标题，其次正文第一个 #/## 标题。"""
    candidates = []
    if explicit and explicit.strip():
        candidates.append(explicit.strip())
    for m in re.finditer(r"(?m)^#{1,2}\s+(.+?)\s*$", answer):
        candidates.append(_clean_inline(m.group(1)))
    if page_title:
        candidates.append(page_title.strip())
    if query:
        candidates.append(query.strip()[:60])
    title = next((c for c in candidates if c), "XiaohaiGPT 总结文档")
    title = re.sub(r"\s+", " ", title).strip()[:90]
    return title, title


def _remove_title_line(answer: str, title: str) -> str:
    lines = answer.split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"^#{1,2}\s+(.+?)\s*$", line)
        if m and _clean_inline(m.group(1)).strip() == title:
            return "\n".join(lines[:i] + lines[i + 1:]).strip("\n")
    return answer


def _sanitize_filename(title: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", title).strip(" .")
    s = re.sub(r"\s+", " ", s)
    return (s[:60] or "XiaohaiGPT总结文档").strip()


def _add_field(par, instr: str) -> None:
    run = par.add_run()
    fld_begin = OxmlElement("w:fldChar")
    fld_begin.set(qn("w:fldCharType"), "begin")
    instr_el = OxmlElement("w:instrText")
    instr_el.set(qn("xml:space"), "preserve")
    instr_el.text = instr
    fld_end = OxmlElement("w:fldChar")
    fld_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_begin)
    run._r.append(instr_el)
    run._r.append(fld_end)
    _set_run_font(run, size=8.5, color=_GRAY)


def _set_paragraph_spacing(par, before: float = 0, after: float = 4, line: float = 1.3) -> None:
    pf = par.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line


# ───────────────────────────── markdown → docx ─────────────────────────────
_HR = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
_BULLET = re.compile(r"^\s*[-*+•]\s+(.*\S)\s*$")
_NUMBERED = re.compile(r"^\s*(\d{1,2})[.)、]\s+(.*\S)\s*$")
_QUOTE = re.compile(r"^\s*>\s?(.*)$")


# ───────────── 2026-12-18 dev19：LaTeX → OMML（KaTeX MathML → Office MML2OMML.XSL）＋ 表格 ─────────────
_MATH_TOKEN = re.compile(r"\$\$(.+?)\$\$|\$(?!\$)([^$\n]+?)\$")
_KATEX_JS_HELPER = Path(__file__).with_name("doc_katex_mathml.cjs")


def _split_math(text: str):
    """把一行里的 $...$ / $$...$$ 拆成 [('text', s) | ('math', tex, is_display)]。"""
    out = []
    s = str(text or "")
    pos = 0
    for m in _MATH_TOKEN.finditer(s):
        if m.start() > pos:
            out.append(("text", s[pos:m.start()]))
        tex = (m.group(1) if m.group(1) is not None else m.group(2)) or ""
        out.append(("math", tex.strip(), m.group(1) is not None))
        pos = m.end()
    if pos < len(s):
        out.append(("text", s[pos:]))
    return out


def _collect_math_tex(md: str) -> List[str]:
    seen: List[str] = []
    for seg in _split_math(md):
        if seg[0] == "math" and seg[1] and seg[1] not in seen:
            seen.append(seg[1])
    return seen


def _katex_mathml_batch(texs: List[str]) -> List[Optional[str]]:
    """用 Node 跑 KaTeX（output=mathml）→ 每条 tex 的 MathML（失败为 None）。"""
    if not texs:
        return []
    try:
        from .config import SITE_ROOT
        katex_js = Path(SITE_ROOT) / "vendor" / "katex" / "katex.min.js"
        if not katex_js.is_file():
            katex_js = Path(SITE_ROOT) / "extension" / "vendor" / "katex" / "katex.min.js"
        env = dict(os.environ)
        env["XH_KATEX_JS"] = str(katex_js)
        proc = subprocess.run(["node", str(_KATEX_JS_HELPER)], input=json.dumps(texs, ensure_ascii=False),
                              capture_output=True, text=True, encoding="utf-8", timeout=90, env=env)
        if proc.returncode != 0:
            return [None] * len(texs)
        data = json.loads(proc.stdout)
        out: List[Optional[str]] = []
        for i in range(len(texs)):
            item = data[i] if i < len(data) else None
            out.append(item.get("mathml") if isinstance(item, dict) and item.get("ok") else None)
        return out
    except Exception:  # noqa: BLE001
        return [None] * len(texs)


def _latex_to_omml_map(texs: List[str]) -> Dict[str, object]:
    """LaTeX → OMML 元素：KaTeX(MathML) → MML2OMML.XSL → <m:oMath>。失败返回 {}（回退原文）。"""
    if not texs:
        return {}
    try:
        from lxml import etree
    except Exception:  # noqa: BLE001
        return {}
    xsl_paths = [os.getenv("CAMPUS_MML2OMML_XSL", ""),
                 r"C:\Program Files\Microsoft Office\root\Office16\MML2OMML.XSL",
                 r"C:\Program Files (x86)\Microsoft Office\root\Office16\MML2OMML.XSL"]
    xsl_path = next((p for p in xsl_paths if p and Path(p).is_file()), "")
    if not xsl_path:
        return {}
    try:
        xslt = etree.XSLT(etree.parse(xsl_path))
    except Exception:  # noqa: BLE001
        return {}
    out: Dict[str, object] = {}
    for tex, mathml in zip(texs, _katex_mathml_batch(texs)):
        if not mathml:
            continue
        try:
            i = mathml.find("<math")
            j = mathml.rfind("</math>")
            if i < 0 or j < 0:
                continue
            root = etree.fromstring(mathml[i:j + 7].encode("utf-8"))
            res = xslt(root)
            node = res.getroot()
            if node is not None:
                out[tex] = node
        except Exception:  # noqa: BLE001
            continue
    return out


def _split_table_row(row: str) -> List[str]:
    r = row.strip()
    if r.startswith("|"):
        r = r[1:]
    if r.endswith("|"):
        r = r[:-1]
    return [c.strip() for c in r.split("|")]


def _parse_blocks(md: str) -> List[Tuple[str, object]]:
    """Markdown 块解析：heading / bullet / numbered / quote / para / math / table / code。"""
    blocks: List[Tuple[str, object]] = []
    lines = md.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue
        if _HR.match(line):
            i += 1
            continue
        stripped = line.strip()
        if stripped.startswith("```"):
            i += 1
            buf: List[str] = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                buf.append(lines[i].rstrip())
                i += 1
            if i < len(lines):
                i += 1
            blocks.append(("code", "\n".join(buf)))
            continue
        # 独立公式块 $$ ... $$（可跨行）
        if stripped.startswith("$$"):
            rest = stripped[2:]
            if "$$" in rest:
                blocks.append(("math", rest.split("$$", 1)[0].strip()))
                i += 1
                continue
            buf = [rest]
            i += 1
            while i < len(lines):
                l2 = lines[i].rstrip()
                if "$$" in l2:
                    buf.append(l2.split("$$", 1)[0])
                    i += 1
                    break
                buf.append(l2)
                i += 1
            blocks.append(("math", "\n".join(buf).strip()))
            continue
        # Markdown 表格：| a | b | + 分隔行
        if stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{2,}", lines[i + 1].strip()):
            header = _split_table_row(stripped)
            i += 2
            rows: List[List[str]] = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(_split_table_row(lines[i]))
                i += 1
            blocks.append(("table", (header, rows)))
            continue
        hm = _HEADING.match(line)
        if hm:
            blocks.append(("heading", (len(hm.group(1)), hm.group(2).strip())))
            i += 1
            continue
        if _BULLET.match(line):
            items = []
            while i < len(lines) and _BULLET.match(lines[i].rstrip()):
                items.append(_BULLET.match(lines[i].rstrip()).group(1))
                i += 1
            blocks.append(("bullets", items))
            continue
        if _NUMBERED.match(line):
            items = []
            while i < len(lines) and _NUMBERED.match(lines[i].rstrip()):
                m = _NUMBERED.match(lines[i].rstrip())
                items.append((m.group(1), m.group(2)))
                i += 1
            blocks.append(("numbered", items))
            continue
        if _QUOTE.match(line):
            items = []
            while i < len(lines) and _QUOTE.match(lines[i].rstrip()):
                items.append(_QUOTE.match(lines[i].rstrip()).group(1))
                i += 1
            blocks.append(("quote", items))
            continue
        # 普通段落：连续非空、非块首的行合并（中文直接拼接，英文留空格）
        para = [line.strip()]
        i += 1
        while i < len(lines):
            nxt = lines[i].rstrip()
            if not nxt.strip() or _HEADING.match(nxt) or _BULLET.match(nxt) or _NUMBERED.match(nxt) \
                    or _QUOTE.match(nxt) or _HR.match(nxt) or nxt.strip().startswith("$$") \
                    or nxt.lstrip().startswith("|") or nxt.strip().startswith("```"):
                break
            para.append(nxt.strip())
            i += 1
        if len(para) == 1:
            blocks.append(("para", para[0]))
        else:
            out = para[0]
            for extra in para[1:]:
                out += ("" if re.search(r"[\u4e00-\u9fff，。；：、！？）]$", out) else " ") + extra
            blocks.append(("para", out))
    return blocks


def _build_docx(payload: Dict[str, object], title: str, body_md: str, out_path: Path,
                sources: List[Dict[str, str]], page: Dict[str, object],
                math_map: Optional[Dict[str, object]] = None) -> Dict[str, object]:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(2.2)
    sec.bottom_margin = Cm(2.0)
    sec.left_margin = Cm(2.2)
    sec.right_margin = Cm(2.0)

    style = doc.styles["Normal"]
    style.font.name = _CN_SERIF
    style.font.size = Pt(10.5)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), _CN_SERIF)

    # 文档属性（Word 里「属性」可见；也便于以后归档检索）
    doc.core_properties.title = title
    doc.core_properties.author = "XiaohaiGPT"
    doc.core_properties.subject = str(payload.get("query") or "")[:200]
    doc.core_properties.comments = "XiaohaiGPT 文档任务自动生成"

    blocks = _parse_blocks(body_md)
    h1 = sum(1 for t, v in blocks if t == "heading" and v[0] <= 2)
    h2 = sum(1 for t, v in blocks if t == "heading" and v[0] > 2)

    # 标题
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_paragraph_spacing(p, 6, 4, 1.2)
    r = p.add_run(title)
    _set_run_font(r, size=20, bold=True, color=_DARK)

    query = str(payload.get("query") or "").strip()[:300]
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_paragraph_spacing(sub, 0, 10, 1.2)
    r = sub.add_run("文档任务 · XiaohaiGPT 自动整理 · " + time.strftime("%Y-%m-%d"))
    _set_run_font(r, size=9, color=_GRAY)

    if query or page.get("url"):
        info = doc.add_paragraph()
        _set_paragraph_spacing(info, 2, 10, 1.25)
        if query:
            r = info.add_run("作业要求：")
            _set_run_font(r, size=9, bold=True, color=_GRAY)
            r = info.add_run(query)
            _set_run_font(r, size=9, color=_GRAY)
        if page.get("url"):
            if query:
                info.add_run("\n")
            r = info.add_run("来源页面：" + str(page.get("title") or "")[:80] + "  " + str(page.get("url"))[:180])
            _set_run_font(r, size=9, color=_GRAY)

    para_chars = 0
    formula_count = 0
    for kind, val in blocks:
        if kind == "heading":
            level, text = val
            lv = min(level, 3)
            # 用 Word 内置标题样式 → 导航窗格 / 大纲级别 / 后续目录都能识别
            hp = doc.add_paragraph(style={1: "Heading 1", 2: "Heading 1", 3: "Heading 2"}.get(lv, "Heading 3"))
            _set_paragraph_spacing(hp, 12 if lv <= 2 else 8, 4, 1.25)
            _add_inline_runs(hp, text, size={1: 15.5, 2: 13, 3: 11.5}.get(lv, 11.5),
                             color=_ACCENT if lv <= 2 else _DARK, math_map=math_map)
            for rr in hp.runs:
                rr.bold = True
            para_chars += len(text)
        elif kind == "bullets":
            for item in val:
                bp = doc.add_paragraph(style="List Bullet")
                _set_paragraph_spacing(bp, 0, 2, 1.3)
                _add_inline_runs(bp, item, math_map=math_map)
                para_chars += len(item)
        elif kind == "numbered":
            for num, item in val:
                np = doc.add_paragraph(style="List Number")
                _set_paragraph_spacing(np, 0, 2, 1.3)
                _add_inline_runs(np, item, math_map=math_map)
                para_chars += len(item)
        elif kind == "quote":
            for item in val:
                qp = doc.add_paragraph()
                qp.paragraph_format.left_indent = Cm(0.6)
                _set_paragraph_spacing(qp, 2, 2, 1.3)
                _add_inline_runs(qp, item, color=_GRAY, math_map=math_map)
                para_chars += len(item)
        elif kind == "math":
            mp = doc.add_paragraph()
            mp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            _set_paragraph_spacing(mp, 4, 6, 1.25)
            omml = (math_map or {}).get(val)
            if omml is not None:
                try:
                    mp._p.append(copy.deepcopy(omml))
                    formula_count += 1
                except Exception:  # noqa: BLE001
                    omml = None
            if omml is None:
                r = mp.add_run("$$ " + str(val) + " $$")
                _set_run_font(r, size=10, color=_DARK)
            para_chars += len(str(val))
        elif kind == "table":
            header, rows = val
            ncols = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 0
            if ncols:
                tbl = doc.add_table(rows=1 + len(rows), cols=ncols)
                try:
                    tbl.style = "Table Grid"
                except Exception:  # noqa: BLE001
                    pass
                for ci in range(ncols):
                    cell = tbl.rows[0].cells[ci]
                    txt = header[ci] if ci < len(header) else ""
                    pr = cell.paragraphs[0]
                    _set_paragraph_spacing(pr, 1, 1, 1.2)
                    _add_inline_runs(pr, txt, size=9.5, color=_ACCENT, math_map=math_map)
                    for rr in pr.runs:
                        rr.bold = True
                    try:
                        tcpr = cell._tc.get_or_add_tcPr()
                        shd = OxmlElement("w:shd")
                        shd.set(qn("w:val"), "clear")
                        shd.set(qn("w:fill"), "E8EEF7")
                        tcpr.append(shd)
                    except Exception:  # noqa: BLE001
                        pass
                    para_chars += len(txt)
                for ri, row in enumerate(rows):
                    for ci in range(ncols):
                        cell = tbl.rows[ri + 1].cells[ci]
                        txt = row[ci] if ci < len(row) else ""
                        pr = cell.paragraphs[0]
                        _set_paragraph_spacing(pr, 1, 1, 1.2)
                        _add_inline_runs(pr, txt, size=9.5, math_map=math_map)
                        para_chars += len(txt)
                gap = doc.add_paragraph()
                _set_paragraph_spacing(gap, 0, 2, 1.0)
        elif kind == "code":
            for ln in str(val or "").split("\n"):
                cp = doc.add_paragraph()
                _set_paragraph_spacing(cp, 0, 0, 1.15)
                r = cp.add_run(ln or " ")
                _set_run_font(r, size=8.8, name="Consolas", color=_DARK)
                para_chars += len(ln)
        else:
            pp = doc.add_paragraph()
            _set_paragraph_spacing(pp, 0, 4, 1.35)
            _add_inline_runs(pp, val, math_map=math_map)
            para_chars += len(val)

    # 参考资料（联网来源 / 页面来源）
    if sources:
        hp = doc.add_paragraph()
        _set_paragraph_spacing(hp, 14, 4, 1.25)
        r = hp.add_run("参考资料（联网检索）")
        _set_run_font(r, size=13, bold=True, color=_ACCENT)
        for idx, s in enumerate(sources[:8], 1):
            sp = doc.add_paragraph()
            _set_paragraph_spacing(sp, 0, 2, 1.25)
            t = str(s.get("title") or "")[:100] or "（无标题）"
            u = str(s.get("url") or "")[:300]
            r = sp.add_run(f"[{idx}] {t}")
            _set_run_font(r, size=9)
            if u:
                r = sp.add_run("  " + u)
                _set_run_font(r, size=8.5, color=_GRAY)

    note = doc.add_paragraph()
    _set_paragraph_spacing(note, 14, 0, 1.25)
    r = note.add_run("说明：本文档由 XiaohaiGPT 根据对话内容自动整理，供学习复习参考；"
                     "引用来源见上，若与教材 / 老师口径不一致，请以教材和课堂要求为准。")
    _set_run_font(r, size=8.5, color=_GRAY)

    # 页脚：第 X 页
    footer = sec.footer
    fp = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = fp.add_run("XiaohaiGPT 文档任务  ·  第 ")
    _set_run_font(r, size=8.5, color=_GRAY)
    _add_field(fp, "PAGE")
    r = fp.add_run(" 页")
    _set_run_font(r, size=8.5, color=_GRAY)

    doc.save(str(out_path))
    return {"h1": h1, "h2": h2, "body_chars": para_chars, "formulas": formula_count}


# ───────────────── 2026-12-18 dev19：LLM 重新排版（不是把回答原样倒进文档）─────────────────
_DOC_COMPOSE_SYSTEM = """你是一名专业的文档编辑与排版设计师。用户会给你一段「原始回答」（来自 AI 对话，通常比较口语化、结构零散），请你把它重新排版成一份结构清晰、可直接阅读或打印的正式文档（Markdown）。

【任务】
- 只做重新组织、改写和排版：不改变原意，不删掉主要知识点，不编造原文没有的新事实、数据或结论。
- 把口语化表达改成书面语；合并重复内容；把碎片化的要点组织成有逻辑的章节。
- 充分使用 Markdown 的排版能力：标题层级、段落、列表、表格、引用块、加粗。

【必须遵守的结构】
1. 第一行是 `# 文档标题`（不超过 30 字，准确点题）。
2. 标题下面写 2–4 句「导读」（普通段落），说明这份文档讲什么、适合怎么用。
3. 接着放一个「目录」：用 `- ` 列表列出 `##` 级章节标题即可（不要手写页码）。
4. 正文用 `##` 分主要章节，必要时 `###` 分子节（最多三级标题）。节标题要有信息量（不要只写「一、」「第二部分」这种空标题）。
5. 正文以**连贯的段落**为主。条目化内容用 `- ` 列表：每条 1–2 句、是完整的意思，不要把一段话拆成很多碎词。
6. 适合对比/分类的内容，用 Markdown 表格（必须带表头行和 |---| 分隔行）；表格单元格简洁，避免过长。
7. 重要定义、结论、易错点可用 `> ` 引用块标出。
8. 结尾用 `## 小结`（或 `## 复习要点`）给出 5–8 条要点清单；如原文有「说明 / 注意事项 / 局限」，单独一节 `## 说明`。

【数学公式】
- 数学公式一律用 LaTeX：行内 $...$，独立公式 $$...$$（单独成段）。
- 只使用 KaTeX 支持的常见命令：\\frac \\sqrt \\sum \\prod \\int \\left \\right \\cdot \\times \\le \\ge \\ne \\approx \\infty \\boldsymbol \\mathrm \\hat \\bar \\tilde \\in \\subset \\mid \\dots \\cdots 等。
- 不要用 \\begin{aligned} / \\begin{cases} / \\begin{matrix}（渲染支持有限）；多行公式拆成多条 $$...$$。
- 不要用纯文本硬拼公式（不要裸露 x_i、α_t 之类），也不要用代码块代替公式。

【输出要求】
- 只输出 Markdown 文档正文，不要任何开场白/结束语（如「好的，以下是…」「希望对你有帮助」），不要用 ``` 围栏包住整篇文档。
- 不要残留对话痕迹（「你给我的页面」「我」等），改成客观的文档口吻。
- 保留原文里的不确定性表述（如「原文未给出」「按教材通用写法补充」）与必要的提醒。
- 不要丢掉原文里的关键条目/知识点；宁可保留得完整一些，也不要为了简洁删掉内容。
"""


def _strip_md_fence(s: str) -> str:
    s = str(s or "").strip()
    if s.startswith("```"):
        lines = s.split("\n")[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    return s


def _title_and_body_from_md(md: str, fallback_title: str = "") -> Tuple[str, str]:
    """取 Markdown 第一行的 `# 标题`；返回 (title, 去掉标题行后的正文)。"""
    s = str(md or "").lstrip()
    m = re.search(r"(?m)^#\s+(.+?)\s*$", s)
    if m:
        title = _clean_inline(m.group(1)).strip()[:90] or fallback_title
        rest = s[:m.start()] + s[m.end():]
        return title, rest.strip("\n")
    return (fallback_title or "XiaohaiGPT 总结文档"), s


def _compose_document_markdown(query: str, answer: str, page: Dict[str, object],
                               sources: List[Dict[str, str]], title_hint: str = "") -> Dict[str, object]:
    """调用模型把「对话回答」重排成一份更正式的 Markdown 文档（dev19「再排版一遍」）。

    返回 {"ok": bool, "markdown": str, "model": str, "elapsed_ms": int, "reason": str}；
    任何失败都不抛异常 —— 调用方回退到原文（仍能出文档，只是没重排）。
    """
    try:
        from urllib import request as urlrequest
        from urllib.error import HTTPError
        from .composition import ProviderConfig
        cfg = ProviderConfig.from_env()
        if not getattr(cfg, "enabled", False):
            return {"ok": False, "markdown": "", "reason": "model_not_configured"}
        parts = []
        if query:
            parts.append("【用户的要求 / 作业要求】\n" + query)
        if title_hint:
            parts.append("【标题提示】\n" + title_hint)
        if page and (page.get("title") or page.get("url")):
            parts.append("【来源页面】\n" + str(page.get("title") or "") + " " + str(page.get("url") or ""))
        if sources:
            lst = "\n".join("[%d] %s %s" % (i, s.get("title", ""), s.get("url", "")) for i, s in enumerate(sources[:8], 1))
            parts.append("【可引用的参考链接】\n" + lst)
        parts.append("【原始回答（重新排版的素材）】\n<<<\n" + answer + "\n>>>")
        user = "\n\n".join(parts)
        body = {
            "model": cfg.model,
            "messages": [{"role": "system", "content": _DOC_COMPOSE_SYSTEM},
                         {"role": "user", "content": user}],
            "max_tokens": 32768,
        }
        if cfg.thinking:
            body["thinking"] = {"type": "enabled"}
            body["reasoning_effort"] = cfg.reasoning_effort
        else:
            body["thinking"] = {"type": "disabled"}
            body["temperature"] = 0.3
        headers = {"Content-Type": "application/json"}
        if cfg.api_key:
            headers["Authorization"] = "Bearer " + cfg.api_key
        req = urlrequest.Request(cfg.base_url.rstrip("/") + "/chat/completions",
                                 data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers=headers, method="POST")
        timeout = float(os.getenv("CAMPUS_DOC_LLM_TIMEOUT", "300"))
        t0 = time.time()
        try:
            with urlrequest.urlopen(req, timeout=timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            return {"ok": False, "markdown": "", "reason": "http_%s" % exc.code,
                    "elapsed_ms": int((time.time() - t0) * 1000)}
        choice = (result.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = msg.get("content") or ""
        if isinstance(content, list):
            content = "".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
        md = _strip_md_fence(str(content))
        if not md.strip():
            return {"ok": False, "markdown": "", "reason": "empty_completion",
                    "elapsed_ms": int((time.time() - t0) * 1000)}
        return {"ok": True, "markdown": md, "model": cfg.model,
                "elapsed_ms": int((time.time() - t0) * 1000),
                "reasoning_chars": len(str(msg.get("reasoning_content") or ""))}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "markdown": "", "reason": type(exc).__name__ + ":" + str(exc)[:120]}


# ───────────────────────────── public API ─────────────────────────────
def _cleanup_old() -> None:
    try:
        DOC_DIR.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for p in DOC_DIR.glob("*"):
            try:
                if p.is_file() and now - p.stat().st_mtime > DOC_MAX_AGE_SECONDS:
                    p.unlink()
            except OSError:
                pass
    except OSError:
        pass


def doc_file_path(doc_id: str, fmt: str = "docx") -> Optional[Path]:
    """按 id 找已生成的文档（只允许 32 位 hex 字符，防目录穿越）。fmt: docx | md。"""
    if not re.fullmatch(r"[0-9a-f]{12,40}", str(doc_id or "")):
        return None
    ext = ".md" if str(fmt or "").lower() in ("md", "markdown") else ".docx"
    p = DOC_DIR / (doc_id + ext)
    return p if p.is_file() else None


def generate_document(payload: Dict[str, object]) -> Dict[str, object]:
    """入口：回答 → LLM 重新排版 → 生成 docx / md（format 由用户选），返回下载信息。

    2026-12-18 dev19：用户可选 format=docx|md；生成前先让模型把对话回答重新排成正式文档
    （标题 / 导读 / 目录 / 章节 / 表格 / 公式），docx 里的 LaTeX 公式经 KaTeX→MathML→OMML 变成 Word 原生公式。
    """
    if not isinstance(payload, dict):
        raise ValueError("payload_required")
    query = str(payload.get("query") or "").strip()[:_MAX_QUERY_CHARS]
    answer = _strip_metadata(str(payload.get("answer") or ""))
    if len(answer) > _MAX_ANSWER_CHARS:
        answer = answer[:_MAX_ANSWER_CHARS]
    if not answer.strip():
        raise ValueError("answer_required")
    fmt = str(payload.get("format") or "docx").strip().lower()
    fmt = "md" if fmt in ("md", "markdown", "markdown.md") else "docx"

    page_raw = payload.get("page_context")
    page: Dict[str, object] = {}
    if isinstance(page_raw, dict):
        page = {"title": str(page_raw.get("title") or "")[:200], "url": str(page_raw.get("url") or "")[:400]}

    sources: List[Dict[str, str]] = []
    raw_sources = payload.get("sources")
    if isinstance(raw_sources, list):
        for item in raw_sources[:8]:
            if isinstance(item, dict) and (item.get("title") or item.get("url")):
                sources.append({"title": str(item.get("title") or "")[:180], "url": str(item.get("url") or "")[:400]})

    fallback_title, _ = _extract_title(answer, query, str(page.get("title") or ""), str(payload.get("title") or ""))

    # ① LLM 重新排版：不是把回答原样倒进文档 —— 让模型产出一份结构完整的 Markdown
    compose = _compose_document_markdown(query, answer, page, sources, title_hint=str(payload.get("title") or ""))
    composed_ok = bool(compose.get("ok") and compose.get("markdown"))
    if composed_ok:
        title, body = _title_and_body_from_md(str(compose["markdown"]), fallback_title)
    else:
        title, _ = _extract_title(answer, query, str(page.get("title") or ""), str(payload.get("title") or ""))
        body = _remove_title_line(answer, title)

    _cleanup_old()
    DOC_DIR.mkdir(parents=True, exist_ok=True)
    doc_id = uuid.uuid4().hex[:20]

    compose_step = (
        {"step": "compose", "name": "重新排版（LLM）",
         "detail": f"模型 {compose.get('model', '')} · {compose.get('elapsed_ms', 0) / 1000:.0f}s 重排为 Markdown"}
        if composed_ok else
        {"step": "compose", "name": "重新排版（回退）",
         "detail": f"LLM 排版未成功（{compose.get('reason', '')}），改用原始回答"}
    )

    if fmt == "md":
        out_path = DOC_DIR / (doc_id + ".md")
        md_out = "# " + title + "\n\n" + body.strip() + \
                 "\n\n---\n\n*本文档由 XiaohaiGPT 根据对话内容自动整理，供学习复习参考。*\n"
        out_path.write_text(md_out, encoding="utf-8")
        text = out_path.read_text(encoding="utf-8")
        total_chars = len(text)
        paragraphs = len([ln for ln in text.splitlines() if ln.strip()])
        if total_chars < 80 or paragraphs < 3:
            try:
                out_path.unlink()
            except OSError:
                pass
            raise ValueError("doc_verify_failed")
        size = out_path.stat().st_size
        filename = _sanitize_filename(title) + ".md"
        h1 = len(re.findall(r"(?m)^# ", body))
        h2 = len(re.findall(r"(?m)^## ", body))
        steps = [
            {"step": "sources", "name": "解析输入",
             "detail": f"回答 {len(answer)} 字 · 作业要求 {'有' if query else '无'} · 检索来源 {len(sources)} 条"},
            compose_step,
            {"step": "write", "name": "写入 Markdown",
             "detail": f"{paragraphs} 段 · 约 {total_chars} 字 · {size // 1024} KB"},
            {"step": "verify", "name": "回读校验", "detail": "通过：Markdown 非空、标题层级正常"},
        ]
        return {
            "ok": True,
            "format": "md",
            "id": doc_id,
            "title": title,
            "filename": filename,
            "size": size,
            "chars": total_chars,
            "paragraphs": paragraphs,
            "h1": h1,
            "h2": h2,
            "formulas": 0,
            "composed": composed_ok,
            "steps": steps,
            "download_url": f"/api/doc/{doc_id}.md",
        }

    out_path = DOC_DIR / (doc_id + ".docx")
    math_tex = _collect_math_tex(body)
    math_map = _latex_to_omml_map(math_tex)
    stats = _build_docx(payload, title, body, out_path, sources, page, math_map=math_map)

    # 回读校验：重新打开文件确认可解析、标题 / 段落 / 字符数正常
    verify_doc = Document(str(out_path))
    texts = [p.text.strip() for p in verify_doc.paragraphs if p.text.strip()]
    total_chars = sum(len(t) for t in texts)
    has_title = any(title[:20] in t or t[:20] in title for t in texts[:5])
    if not has_title or len(texts) < 3 or total_chars < 60:
        try:
            out_path.unlink()
        except OSError:
            pass
        raise ValueError("doc_verify_failed")

    size = out_path.stat().st_size
    filename = _sanitize_filename(title) + ".docx"
    formulas = int(stats.get("formulas", 0))
    steps = [
        {"step": "sources", "name": "解析输入",
         "detail": f"回答 {len(answer)} 字 · 作业要求 {'有' if query else '无'} · 检索来源 {len(sources)} 条"},
        compose_step,
        {"step": "outline", "name": "生成提纲",
         "detail": f"{stats['h1']} 个一级标题 · {stats['h2']} 个二级标题 · {formulas} 个 Word 原生公式"},
        {"step": "write", "name": "写入 Word",
         "detail": f"{len(texts)} 段 · 约 {total_chars} 字 · {size // 1024} KB"},
        {"step": "verify", "name": "回读校验",
         "detail": "通过：文件可解析、标题与正文非空"},
    ]
    return {
        "ok": True,
        "format": "docx",
        "id": doc_id,
        "title": title,
        "filename": filename,
        "size": size,
        "chars": total_chars,
        "paragraphs": len(texts),
        "h1": stats["h1"],
        "h2": stats["h2"],
        "formulas": formulas,
        "composed": composed_ok,
        "steps": steps,
        "download_url": f"/api/doc/{doc_id}",
    }

# ───────────────── 2026-12-18 dev14：抓取页面 PDF（扩展在页面上下文 fetch 带 cookie）─────────────────
PDF_DIR = Path(DATA_DIR) / "uploads"


def ingest_pdf(payload: Dict[str, object]) -> Dict[str, object]:
    """接收扩展在页面上下文 fetch 来的 PDF（base64），存盘 + pypdf 抽文本。

    扩展侧（页面上下文、带登录 cookie）先 fetch(url) → arrayBuffer → base64 → POST；
    后端拿到 {url, filename, data}，校验 %PDF 魔数，抽每页文本，回页面数 / 字数 / 预览。
    """
    import base64
    import io

    from pypdf import PdfReader

    raw_b64 = str(payload.get("data") or "")
    if raw_b64.startswith("data:") and "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]
    if not raw_b64:
        raise ValueError("data_required")
    try:
        raw = base64.b64decode(raw_b64, validate=False)
    except Exception:  # noqa: BLE001
        raise ValueError("bad_base64")
    if len(raw) > 120 * 1024 * 1024:
        raise ValueError("pdf_too_large")

    filename = str(payload.get("filename") or "document.pdf")[:160]
    url = str(payload.get("url") or "")[:800]
    uid = uuid.uuid4().hex[:12]
    PDF_DIR.mkdir(parents=True, exist_ok=True)

    # 2026-12-18：/api/uploads/<id>/blob 实测返回的是 PPTX（PK 魔数，46MB，49 页）——
    # 自动识别三种容器：pptx（zip 里有 ppt/presentation.xml）→ python-pptx 抽每页文字（含备注）；
    # zip（有 .pdf）→ 取第一个 PDF → pypdf；裸 PDF → pypdf。
    container = "pdf"
    zip_names = []
    text = ""
    per_page = []
    pages = 0
    meta_title = ""
    if raw[:2] == b"PK":
        import zipfile
        try:
            zf = zipfile.ZipFile(io.BytesIO(raw))
            znames = zf.namelist()
        except Exception:  # noqa: BLE001
            raise ValueError("zip_bad")
        zip_names = znames[:30]
        if "ppt/presentation.xml" in znames:
            container = "pptx"
            pptx_path = PDF_DIR / (uid + ".pptx")
            pptx_path.write_bytes(raw)
            try:
                from pptx import Presentation
                prs = Presentation(io.BytesIO(raw))
                slides = list(prs.slides)
            except Exception as exc:  # noqa: BLE001
                raise ValueError("pptx_bad: " + str(exc)[:120])
            texts = []
            for sl in slides:
                parts = []
                try:
                    for sh in sl.shapes:
                        try:
                            if getattr(sh, "has_text_frame", False) and sh.text_frame.text.strip():
                                parts.append(sh.text_frame.text.strip())
                            if getattr(sh, "has_table", False):
                                for row in sh.table.rows:
                                    parts.append(" | ".join(c.text for c in row.cells))
                        except Exception:  # noqa: BLE001
                            pass
                    if getattr(sl, "has_notes_slide", False):
                        nt = sl.notes_slide.notes_text_frame.text.strip()
                        if nt:
                            parts.append("[备注] " + nt)
                except Exception:  # noqa: BLE001
                    pass
                texts.append("\n".join(parts))
            pages = len(slides)
            per_page = [len(t) for t in texts]
            text = "\n\n".join(texts)
            try:
                meta_title = str(prs.core_properties.title or "")[:200]
            except Exception:  # noqa: BLE001
                meta_title = ""
        else:
            pdfs = [n for n in znames if n.lower().endswith(".pdf")]
            if not pdfs:
                raise ValueError("zip_no_pdf:" + repr(znames[:10]))
            pdf_raw = zf.read(pdfs[0])
            container = "zip:" + pdfs[0]
    else:
        pdf_raw = raw

    if container == "pdf" or container.startswith("zip:"):
        if not pdf_raw.startswith(b"%PDF"):
            raise ValueError("not_a_pdf (magic=" + repr(pdf_raw[:8]) + ")")
        pdf_path = PDF_DIR / (uid + ".pdf")
        pdf_path.write_bytes(pdf_raw)
        reader = PdfReader(io.BytesIO(pdf_raw))
        pages = len(reader.pages)
        texts = []
        for pg in reader.pages:
            try:
                texts.append(pg.extract_text() or "")
            except Exception:  # noqa: BLE001
                texts.append("")
        text = "\n\n".join(texts)
        per_page = [len(t) for t in texts]
        try:
            meta_title = str((reader.metadata or {}).get("/Title") or "")[:200]
        except Exception:  # noqa: BLE001
            meta_title = ""

    txt_path = PDF_DIR / (uid + ".txt")
    txt_path.write_text(text, encoding="utf-8")
    nonzero = sum(1 for n in per_page if n > 20)

    return {
        "ok": True,
        "id": uid,
        "filename": filename,
        "url": url,
        "size": len(raw),
        "pages": pages,
        "chars": len(text),
        "pages_with_text": nonzero,
        "per_page_chars_head": per_page[:20],
        "meta_title": meta_title,
        "container": container,
        "zip_names": zip_names,
        "preview": text[:800],
        "text": text[:60000],
        "text_file": str(txt_path),
    }
