"""图片视觉解析：让多模态模型直接读图。

两处用途：

1. **建索引时**把图片转写成可检索、可断言的正文（``transcribe_image``）——
   图片从此能被文字检索命中，也能被 AI 引用作答；
2. **查询时**把命中的图片原图随证据一起发给模型（``image_content_part``）——
   模型可以直接看图，不受转写文字的信息损失影响。

关键实测结论（2026-09-11）：

- 只有 ``deepseek-flash`` 支持识图；``deepseek-v4-pro`` 会回复"看不到图片"。
- **API 不接受公网 URL**（报 ``unsupported image``），必须传 base64 data URI。
- 图片开销：135KB JPEG ≈ 938 prompt tokens；1.1MB PNG ≈ 1039 prompt tokens。
- 该模型是思考模型，reasoning token **计入** ``max_tokens``；调用方必须给足余量，
  否则会拿到空的 ``content``。
"""

import base64
import hashlib
import json
import os
import re
import struct
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib import request
from urllib.error import HTTPError, URLError

from .config import (
    DATA_DIR,
    PROJECT_ROOT,
    SITE_ROOT,
    VISION_ENABLED,
    VISION_MAX_IMAGES_PER_CALL,
    VISION_MAX_IMAGE_BYTES,
    VISION_MAX_IMAGE_SIDE,
    VISION_MODEL,
    VISION_QUERY_ENABLED,
    VISION_TIMEOUT,
    VISION_TRANSCRIBE_MAX_TOKENS,
)

# 转写提示词版本：提示词改了要让它失效，故并入缓存键
TRANSCRIBE_PROMPT_VERSION = "v4"

_CACHE_DIR = DATA_DIR / "vision_cache"

# 校园专名标准表：识图常见错字（如「北邮专享楼」被认成「北部专享楼」）的两层防护——
# ① 把标准名喂进转写提示词，让模型优先匹配；② 转写后按 variants 自动纠正。
# （2026-09-11 用户指出该错字后增设）
_PLACES_PATH = PROJECT_ROOT / "config" / "campus_places.json"

# 线路权威顺序表：密集线路图的相邻关系模型几乎读不准（2026-09-11 实测 1/2 号线与
# 教师专线的顺序全部读错，由用户人工核对后提供）。顺序不交给模型，转写后被本表覆盖。
_ROUTES_PATH = PROJECT_ROOT / "config" / "campus_routes.json"


def load_places() -> List[Dict[str, object]]:
    """读取校园专名表；文件缺失/损坏时降级为空表，绝不影响主流程。

    用 ``utf-8-sig`` 解码：手工编辑（记事本 / PowerShell）很容易带入 BOM，
    普通 ``utf-8`` 解码会让 json 直接报错、整张表静默失效（2026-09-11 踩过）。
    """
    try:
        raw = json.loads(_PLACES_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    entries = raw.get("places") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []
    return [e for e in entries if isinstance(e, dict) and str(e.get("name") or "").strip()]


def places_hint() -> str:
    """给转写提示词用的标准名清单（只列名字，控制提示词长度）。"""
    return "、".join(str(entry.get("name")) for entry in load_places())


def correct_places(text: str) -> Tuple[str, List[str]]:
    """把转写文本里的专名误读替换成标准写法，返回 (新文本, 纠正记录)。

    两条防护规则（否则会改坏正确文本）：
    1. **跳过「是标准名子串」的变体** —— 例如变体「思源」是标准名「思源站」的子串，
       直接 replace 会把已经正确的「思源站」改成「思源站站」。
    2. **长变体优先替换** —— 避免短变体先吃掉长变体的一部分（如「北邮楼」先于「北邮」）。
    """
    fixed = text
    corrections: List[str] = []
    for entry in load_places():
        name = str(entry.get("name")).strip()
        if not name:
            continue
        variants = [
            str(v).strip()
            for v in (entry.get("variants") or [])
            if str(v).strip() and str(v).strip() != name and str(v).strip() not in name
        ]
        for variant in sorted(variants, key=len, reverse=True):
            if variant not in fixed:
                continue
            fixed = fixed.replace(variant, name)
            corrections.append(f"{variant}→{name}")
    return fixed, corrections


def load_routes() -> List[Dict[str, object]]:
    """读取线路权威顺序表；文件缺失/损坏时降级为空表，绝不影响主流程。

    与专名表同样用 ``utf-8-sig`` 解码，容忍手工编辑带入的 BOM。
    """
    try:
        raw = json.loads(_ROUTES_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    entries = raw.get("lines") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return []
    routes: List[Dict[str, object]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        order = [str(station).strip() for station in (entry.get("order") or []) if str(station).strip()]
        if name and len(order) >= 2:
            routes.append({"name": name, "order": order, "loop": bool(entry.get("loop"))})
    return routes


# 行首（可带 markdown 项目符号）就是「线路名 + 冒号」的行才算线路行。
# 这样 ``- 1号线运营时间：06:30 - 17:00``、``- 1号线 Line 1（深蓝）`` 不会被误伤。
_ROUTE_LINE_RE = re.compile(
    r"^(?P<lead>\s*(?:[-*+]\s*)?)(?P<name>[^：:\n→]{1,12}?)\s*(?P<sep>[:：])\s*(?P<tail>.*)$"
)

# 旧版本把纠错记录写进了缓存正文，重新纠错前要先摘掉，否则会越叠越多
_CORRECTION_NOTE_RE = re.compile(r"\n*<!--\s*(?:专名已按|线路顺序已按)[^>]*-->")


def strip_correction_notes(text: str) -> str:
    """摘掉此前写进正文的纠错注释（老缓存里可能带）。"""
    return _CORRECTION_NOTE_RE.sub("", text).strip()


def load_unverified_lines() -> Tuple[set, str]:
    """读取「站点顺序未经核对」的线路名单与替换文案。

    这些线路（陵水公交、县城通勤专线、9/91/92 路等）的站序只有识图转过、没人核对过，
    实测读错过（把「8号食堂」读进了陵水公交）。所以不保留模型读出的顺序，
    一律替换成「顺序未核对」提示 —— **宁可说不知道，也不要给错站序**。
    """
    try:
        raw = json.loads(_ROUTES_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return set(), ""
    block = raw.get("unverified_lines") if isinstance(raw, dict) else None
    if not isinstance(block, dict):
        return set(), ""
    names = {str(n).strip() for n in (block.get("lines") or []) if str(n).strip()}
    return names, str(block.get("replacement") or "").strip()


def correct_routes(text: str) -> Tuple[str, List[str]]:
    """把转写文本里的线路站点顺序替换成权威顺序，返回 (新文本, 纠正记录)。

    只改「行首就是线路名 + 冒号」且「该行含 →」的行——两道门槛保证
    「1号线运营时间：…」「1号线 Line 1（深蓝）」这类行原样保留。
    """
    routes = load_routes()
    unverified, placeholder = load_unverified_lines()
    if not routes and not unverified:
        return text, []
    by_name = {str(route["name"]): route for route in routes}
    corrections: List[str] = []
    out_lines: List[str] = []
    for line in text.splitlines():
        match = _ROUTE_LINE_RE.match(line)
        if match and "→" in match.group("tail"):
            route = by_name.get(match.group("name"))
            if route is not None:
                order = [str(station) for station in route["order"]]  # type: ignore[index]
                suffix = "（环线，首末站相同）" if route.get("loop") else ""
                new_line = (
                    f"{match.group('lead')}{match.group('name')}"
                    f"{match.group('sep')}{' → '.join(order)}{suffix}"
                )
                if new_line.strip() != line.strip():
                    corrections.append(f"{match.group('name')}:站点顺序改用人工核对版")
                out_lines.append(new_line)
                continue
            # 未核对线路：丢掉模型读出的站序，换成「顺序未核对」提示
            if match.group("name") in unverified and placeholder:
                new_line = (
                    f"{match.group('lead')}{match.group('name')}"
                    f"{match.group('sep')}{placeholder}"
                )
                if new_line.strip() != line.strip():
                    corrections.append(f"{match.group('name')}:站序未核对，已剔除模型读出的顺序")
                out_lines.append(new_line)
                continue
        out_lines.append(line)
    return "\n".join(out_lines), corrections


# 行首（可带项目符号）就是「线路名 + 运营时间」的行
_HOURS_LINE_RE = re.compile(
    r"^(?P<lead>\s*(?:[-*+]\s*)?)(?P<name>[^：:\n→]{1,12}?)\s*运营时间\s*(?P<sep>[:：])\s*(?P<tail>.*)$"
)


def load_hours() -> Dict[str, str]:
    """读取线路权威运营时间表（``campus_routes.json`` 的 ``hours`` 字段）。"""
    try:
        raw = json.loads(_ROUTES_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    hours = raw.get("hours") if isinstance(raw, dict) else None
    if not isinstance(hours, dict):
        return {}
    return {str(k).strip(): str(v).strip() for k, v in hours.items() if str(k).strip() and str(v).strip()}


def correct_hours(text: str) -> Tuple[str, List[str]]:
    """把「X运营时间：…」的行替换成权威时刻。

    2026-09-16 用户核对发现：识图把 **陵水公交夜11路** 的 17:40-24:00
    误挂到了摆渡车 **2号线** 上（摆渡车末班其实是 19:00）。时刻这类数字
    模型同样容易串行，所以和站点顺序一样，改由本表覆盖。
    只改「线路名 + 运营时间 + 冒号」开头的行，`图例：` `备注：` 之类不受影响。
    """
    hours = load_hours()
    if not hours:
        return text, []
    corrections: List[str] = []
    out_lines: List[str] = []
    for line in text.splitlines():
        match = _HOURS_LINE_RE.match(line)
        if match:
            name = match.group("name")
            # 「摆渡车运营时间」在表里的键是「摆渡车」
            value = hours.get(name) or hours.get(name.replace("运营", ""))
            if value is not None and value not in match.group("tail"):
                new_line = f"{match.group('lead')}{name}运营时间{match.group('sep')}{value}"
                corrections.append(f"{name}:运营时间改用核对版 {value}")
                out_lines.append(new_line)
                continue
        out_lines.append(line)
    return "\n".join(out_lines), corrections


def apply_corrections(text: str) -> str:
    """转写文本的统一后处理：专名纠错 + 线路顺序纠错，并附一条纠错记录。

    **正文幂等**：对已纠正过的文本再跑一遍，正文一字不变（纠错注释按本次实际命中的
    规则重写，故带注释的整体字符串可能不同）。正因如此，它可以放在缓存出口处反复
    应用 —— 改 ``config/*.json`` 后无需让缓存失效，``build --force`` 重建索引即可生效。
    """
    text = strip_correction_notes(text)
    text, place_fixes = correct_places(text)
    text, route_fixes = correct_routes(text)
    # 顺序纠错会把整行换成「A → B → C」，随后再修时刻行
    text, hours_fixes = correct_hours(text)
    notes: List[str] = []
    if place_fixes:
        notes.append("专名已按《校园专名标准表》纠正：" + "；".join(place_fixes))
    if route_fixes:
        notes.append("线路顺序已按《线路权威顺序表》纠正：" + "；".join(route_fixes))
    if hours_fixes:
        notes.append("运营时间已按《线路权威顺序表》纠正：" + "；".join(hours_fixes))
    if notes:
        text += "\n\n<!-- " + " | ".join(notes) + " -->"
    return text

_MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

# 转写提示词：目标是产出可直接进 RAG 的正文，而不是"这张图展示了…"式的描述。
TRANSCRIBE_PROMPT = (
    "你在为校园知识库做图片转写。请把这张图片的内容完整、忠实地转成可检索的文字：\n"
    "- 表格：转成 Markdown 表格，保留表头与全部数据行，不要漏行。\n"
    "- 地图 / 线路图 / 交通图：**先在正文最前面写一段「线路速览」**——每条线路各占一行，"
    "格式为「线路名：起点 → 第2站 → … → 终点」，把该线路沿行进方向经过的站点按顺序列全；"
    "**然后**再另起小节展开图例、运营时间、换乘说明等细节。站点顺序是本类图片最关键的信息"
    "（用户会问「X 的下一站是哪」「1号线经过哪些站」），务必逐站核对；"
    "若相邻关系看不清，就在该处标「（顺序不确定）」，绝不硬猜。\n"
    "- 日历 / 校历 / 时间表：按时间顺序列出日期与对应事件。\n"
    "- 截图 / 海报 / 通知：按阅读顺序转写文字，保留标题层级与编号。\n"
    "- 图表：写出坐标轴含义与可读到的数值。\n"
    "严格要求：只写图片上真实存在的内容；看不清或不确定的部分标注「（看不清）」，"
    "绝不猜测、绝不补全、绝不添加图片上没有的信息。\n"
    "直接输出转写正文，不要写「这张图片显示了」「以下是转写」之类的开场白。"
)


def _api_config() -> Tuple[str, str, str]:
    """返回 (base_url, api_key, model)。"""
    base_url = (os.getenv("CAMPUS_LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")
    api_key = os.getenv("CAMPUS_LLM_API_KEY") or ""
    model = VISION_MODEL or (os.getenv("CAMPUS_LLM_MODEL") or "deepseek-flash")
    return base_url, api_key, model


def vision_available() -> bool:
    """视觉能力是否可用（开关打开且有凭据）。"""
    if not VISION_ENABLED:
        return False
    _base, api_key, _model = _api_config()
    return bool(api_key)


def image_mime(path: Path) -> str:
    return _MIME_BY_SUFFIX.get(Path(path).suffix.lower(), "image/jpeg")


def image_dimensions(raw: bytes) -> Optional[Tuple[int, int]]:
    """从文件头读图片宽高（PNG/JPEG），不整体解码；读不到返回 None。"""
    if raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24:
        return struct.unpack(">II", raw[16:24])
    if raw[:2] == b"\xff\xd8":                     # JPEG：扫到 SOF 段
        i = 2
        while i + 9 < len(raw):
            if raw[i] != 0xFF:
                i += 1
                continue
            marker = raw[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                height, width = struct.unpack(">HH", raw[i + 5:i + 9])
                return (width, height)
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + struct.unpack(">H", raw[i + 2:i + 4])[0]
    return None


def _downscale_image(path: Path) -> Optional[bytes]:
    """把超大图片缩到最长边 <= VISION_MAX_IMAGE_SIDE，返回 PNG 字节。

    实测接口会拒收过大的图（10505x5169 → "unsupported image"），
    4000px 可正常识别。用 PyMuPDF（服务器已有）缩放，不引入新依赖。
    """
    try:
        import pymupdf  # type: ignore
    except ImportError:
        return None
    try:
        doc = pymupdf.open(str(path))
        if doc.page_count < 1:
            return None
        page = doc[0]
        longest = max(page.rect.width, page.rect.height)
        if longest <= 0:
            return None
        scale = min(1.0, VISION_MAX_IMAGE_SIDE / longest)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
        return pix.tobytes("png")
    except Exception:
        return None


def image_data_uri(path: Path) -> Optional[str]:
    """把图片读成 data URI；不存在 / 过大 / 读失败返回 None。

    超过 ``VISION_MAX_IMAGE_SIDE`` 的大图会先降采样——接口对超大图直接拒收。
    """
    p = Path(path)
    try:
        if not p.is_file():
            return None
        size = p.stat().st_size
        if size <= 0 or size > VISION_MAX_IMAGE_BYTES:
            return None
        raw = p.read_bytes()
    except OSError:
        return None
    mime = image_mime(p)
    dimensions = image_dimensions(raw)
    if dimensions and max(dimensions) > VISION_MAX_IMAGE_SIDE:
        scaled = _downscale_image(p)
        if scaled:
            raw, mime = scaled, "image/png"
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def image_content_part(path: Path, label: str = "") -> Optional[Dict[str, object]]:
    """构造 OpenAI 兼容的 image_url content part（label 用于提示词里指代该图）。"""
    uri = image_data_uri(path)
    if not uri:
        return None
    return {"type": "image_url", "image_url": {"url": uri}}


def _post_chat(base_url: str, api_key: str, payload: Dict[str, object]) -> Dict[str, object]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = request.Request(f"{base_url}/chat/completions", data=data, headers=headers, method="POST")
    with request.urlopen(req, timeout=VISION_TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _message_text(result: Dict[str, object]) -> str:
    try:
        message = result["choices"][0]["message"]  # type: ignore[index]
    except (KeyError, IndexError, TypeError):
        return ""
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):  # 少数 provider 返回分片
        return "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    return str(content or "")


def resolve_site_path(file_path: object) -> Optional[Path]:
    """把 ``/files/xxx.png`` 这类站内路径解析成本地绝对路径。"""
    rel = str(file_path or "").replace("\\", "/").lstrip("/")
    if not rel:
        return None
    return Path(SITE_ROOT) / rel


# 追加到系统提示词，告诉模型附带的图片可以怎么用
VISION_SYSTEM_NOTE = (
    "\n\n【关于随消息附上的图片】\n"
    "- 消息里带有 image_url 的是真图片，你可以直接阅读图中的文字、表格、地图与图表，"
    "并据此回答（例如线路图上的站点、校历上的日期、折算表里的数值）。\n"
    "- 引用图片内容时，用与该图片标签一致的编号（如 [S3]）标注来源。\n"
    "- 标注了「仅为参考图」的（V 系列）只能说给用户听、不得作为事实依据断言。\n"
    "- 图片看不清、或与问题无关时照实说明，绝不猜测图中内容。"
)


def context_image_parts(
    context_packet: Dict[str, object],
    max_images: Optional[int] = None,
) -> List[Dict[str, object]]:
    """从 context packet 里挑出要随消息一起发给模型的图片。

    两类来源：
    - ``evidence`` 中 media_type=image 的条目（有 S 编号，可被引用作答）；
    - ``visual_evidence`` 中未被 evidence 覆盖的图片（V 编号，仅作参考）。

    返回可直接拼进 ``user`` content 的 parts 列表（每张图 = 说明文字 + image_url）。
    """
    if not (VISION_ENABLED and VISION_QUERY_ENABLED) or not vision_available():
        return []
    limit = max_images if max_images is not None else VISION_MAX_IMAGES_PER_CALL
    if limit <= 0:
        return []

    candidates: List[Tuple[str, str, object, bool]] = []
    for item in context_packet.get("evidence") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("media_type") or "") == "image":
            candidates.append((str(item.get("evidence_id") or ""), str(item.get("title") or ""), item.get("file_path"), True))
    for item in context_packet.get("visual_evidence") or []:
        if not isinstance(item, dict):
            continue
        candidates.append((str(item.get("evidence_id") or ""), str(item.get("title") or ""), item.get("file_path"), False))

    parts: List[Dict[str, object]] = []
    seen: set = set()
    attached = 0
    for evidence_id, title, file_path, citable in candidates:
        if attached >= limit:
            break
        path = resolve_site_path(file_path)
        if path is None or str(path) in seen:
            continue
        part = image_content_part(path, evidence_id)
        if part is None:
            continue
        seen.add(str(path))
        attached += 1
        label = f"【附图】{evidence_id}《{title}》"
        if not citable:
            label += "（仅为参考图，不得据此断言）"
        parts.append({"type": "text", "text": label})
        parts.append(part)
    return parts


def transcribe_image(path: Path, title: str = "", description: str = "") -> Tuple[str, str]:
    """把图片转写成正文，返回 (content, status)。

    status: ``parsed`` 成功（含命中缓存）/ ``vision_disabled`` 未启用或缺凭据 /
    ``image_unreadable`` 图片读不了 / ``vision_failed`` 调用或解析失败 /
    ``empty`` 模型返回空。

    结果按「图片内容 sha256 + 提示词版本」缓存到 ``data/vision_cache/``：
    索引重建（含 60s 轮询）会反复调用本函数，没有缓存就会对同一张图重复付费。
    """
    if not vision_available():
        return "", "vision_disabled"
    p = Path(path)
    try:
        if not p.is_file():
            return "", "image_unreadable"
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return "", "image_unreadable"

    cache_key = hashlib.sha256(f"{TRANSCRIBE_PROMPT_VERSION}:{digest}".encode("utf-8")).hexdigest()
    cache_file = _CACHE_DIR / f"{cache_key}.txt"
    try:
        if cache_file.is_file():
            cached = cache_file.read_text(encoding="utf-8").strip()
            if cached:
                # 缓存里存的是模型原文，纠错统一在出口做 —— 改 config/*.json 后
                # 不必让缓存失效，重建索引即可让新规则生效。
                return apply_corrections(cached), "parsed"
    except OSError:
        pass

    uri = image_data_uri(p)
    if not uri:
        return "", "image_unreadable"
    base_url, api_key, model = _api_config()
    hint = "；".join(part for part in (title.strip(), description.strip()) if part)
    user_text = TRANSCRIBE_PROMPT
    standard_names = places_hint()
    if standard_names:
        user_text += (
            "\n\n【校内标准名称】图中出现的建筑 / 站点 / 园区设施，请优先按以下**标准写法**输出"
            f"（若图中字形与标准写法不完全一致，以标准写法为准）：{standard_names}"
        )
    if hint:
        user_text += f"\n\n（图片在站内的标题/描述，仅供参考：{hint}）"
    payload = {
        "model": model,
        "max_tokens": VISION_TRANSCRIBE_MAX_TOKENS,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": uri}},
            ],
        }],
    }
    try:
        result = _post_chat(base_url, api_key, payload)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return "", "vision_failed"
    text = _message_text(result).strip()
    # 去掉模型偶发加的 markdown 围栏
    text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
    text = re.sub(r"\s*```$", "", text).strip()
    if not text:
        return "", "empty"
    # 落缓存的是**模型原文**；专名 / 线路顺序纠错在出口处统一施加（见 apply_corrections）
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(text, encoding="utf-8")
    except OSError:
        pass
    return apply_corrections(text), "parsed"
