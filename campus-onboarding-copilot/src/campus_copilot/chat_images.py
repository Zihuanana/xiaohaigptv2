# -*- coding: utf-8 -*-
"""用户随聊天上传的图片（2026-12-19 v2 dev23）。

- 前端把用户选的图片压缩成 data:image/(png|jpeg|webp|gif);base64,... 随
  POST /api/chat | /api/chat/stream 的 ``images: [dataURL, ...]`` 发来。
- 这里做**白名单校验 + 落盘**（data/chat_images/<sha>.<ext>）并返回可访问 URL
  ``/api/chat-images/<sha>.<ext>``；消息记录里只存这些 URL（不把几 MB 的 base64
  塞进 conversations.json）。
- 文件名只由内容的 sha1 组成，**不接受客户端文件名** → 无路径穿越；读取时再
  用正则校验一次。
- 限制：单条消息最多 4 张、单个 dataURL ≤ 3,000,000 字符、总长 ≤ 6,500,000 字符
  （服务端 JSON 上限 CHAT_JSON_MAX_BYTES = 4 MB，前端会再压缩到 1600px JPEG）。
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
from pathlib import Path
from typing import Dict, List, Optional

from .config import DATA_DIR

IMAGE_DIR = Path(DATA_DIR) / "chat_images"
MAX_IMAGES = 4
MAX_DATA_URL = 3_000_000
MAX_TOTAL = 6_500_000

_DATA_RE = re.compile(r"^data:image/(png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$")
_NAME_RE = re.compile(r"^[0-9a-f]{16,48}\.(png|jpg|webp|gif)$")
_EXT_BY_MIME = {"png": "png", "jpeg": "jpg", "jpg": "jpg", "webp": "webp", "gif": "gif"}
_MIME_BY_EXT = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif"}


def normalize_images(raw: object) -> List[str]:
    """校验并返回规范化后的 dataURL 列表（非法项静默跳过）。"""
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    total = 0
    for item in raw[:MAX_IMAGES]:
        s = str(item or "").strip()
        if not s or len(s) > MAX_DATA_URL or not _DATA_RE.match(s):
            continue
        total += len(s)
        if total > MAX_TOTAL:
            break
        out.append(s)
    return out


def _decode(data_url: str) -> Optional[tuple]:
    m = _DATA_RE.match(data_url)
    if not m:
        return None
    mime_sub = m.group(1).lower()
    body = re.sub(r"\s+", "", m.group(2))
    try:
        raw = base64.b64decode(body, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw or len(raw) > 8 * 1024 * 1024:
        return None
    ext = _EXT_BY_MIME.get(mime_sub, "jpg")
    return raw, ext


def save_images(raw: object) -> List[Dict[str, str]]:
    """把 dataURL 图片落盘；返回 [{url, name}]（给前端/对话记录用）。"""
    saved: List[Dict[str, str]] = []
    for data_url in normalize_images(raw):
        decoded = _decode(data_url)
        if decoded is None:
            continue
        raw_bytes, ext = decoded
        sha = hashlib.sha1(raw_bytes).hexdigest()[:24]
        name = f"{sha}.{ext}"
        try:
            IMAGE_DIR.mkdir(parents=True, exist_ok=True)
            path = IMAGE_DIR / name
            if not path.is_file():
                path.write_bytes(raw_bytes)
        except OSError:
            continue
        saved.append({"url": "/api/chat-images/" + name, "name": name})
    return saved


def image_path(name: str) -> Optional[Path]:
    """按文件名取落盘路径（只允许 sha + 白名单后缀）。"""
    n = str(name or "").strip()
    if not _NAME_RE.match(n):
        return None
    path = IMAGE_DIR / n
    try:
        if path.is_file():
            return path
    except OSError:
        return None
    return None


def content_type(path: Path) -> str:
    return _MIME_BY_EXT.get(path.suffix.lower().lstrip("."), "application/octet-stream")
