"""DeepSeek 语音能力（独立工具接口，2026-11-13 全家桶）。

- 语音识别 ASR: POST {base}/v1/tools/asr  multipart/form-data 字段 file
  16-bit PCM WAV 或 Ogg Opus；≤8 MiB；≤120 秒；返回 {"text","duration_ms"}
- 语音合成 TTS: POST {base}/v1/tools/tts  JSON {"text","voice_id","format":"wav"}
  返回 audio/wav 二进制（单次 ≤ 10000 计费字符；我们在前端限 1500 字）

⚠️ API Key 只在服务端用：前端只跟我们的 /api/asr、/api/tts 说话。
"""
from __future__ import annotations

import json
import os
import time
import uuid
from typing import Dict, Optional, Tuple
from urllib import request
from urllib.error import HTTPError

from .composition import ProviderConfig
from .config import voice_settings


class VoiceError(RuntimeError):
    """语音接口失败（带可读的 detail）。"""


class VoiceDisabled(VoiceError):
    pass


def _tools_url(config: ProviderConfig, name: str) -> str:
    base = config.base_url.rstrip("/")
    if base.endswith("/v1"):
        return f"{base}/tools/{name}"
    return f"{base}/v1/tools/{name}"


def _multipart(field: str, filename: str, content_type: str, data: bytes) -> Tuple[bytes, str]:
    boundary = "----xiaohaigpt" + uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return head + data + tail, boundary


def transcribe(audio: bytes, filename: str = "audio.wav",
               content_type: str = "audio/wav", timeout: float = 120.0) -> Dict[str, object]:
    """把一段音频转写成文字。audio 必须是 16-bit PCM WAV 或 Ogg Opus。"""
    settings = voice_settings()
    if not settings.get("asr_enabled"):
        raise VoiceDisabled("asr_disabled")
    limit = int(settings.get("asr_max_bytes") or 8 * 1024 * 1024)
    if not audio:
        raise VoiceError("empty_audio")
    if len(audio) > limit:
        raise VoiceError("audio_too_large")
    config = ProviderConfig.from_env()
    if not config.api_key:
        raise VoiceError("missing_api_key")

    body, boundary = _multipart("file", filename, content_type, audio)
    req = request.Request(
        _tools_url(config, "asr"),
        data=body,
        headers={
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        },
        method="POST",
    )
    started = time.monotonic()
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise VoiceError(f"asr_http_{exc.code}:{detail}") from None
    except Exception as exc:  # noqa: BLE001 - urllib raises many types
        raise VoiceError(f"asr_failed:{type(exc).__name__}:{str(exc)[:160]}") from None
    text = str(payload.get("text") or "").strip()
    return {
        "text": text,
        "duration_ms": payload.get("duration_ms"),
        "elapsed_ms": round((time.monotonic() - started) * 1000),
    }


def synthesize(text: str, voice_id: Optional[str] = None, timeout: float = 120.0) -> bytes:
    """把一段文字合成为 WAV 音频字节。"""
    settings = voice_settings()
    if not settings.get("tts_enabled"):
        raise VoiceDisabled("tts_disabled")
    text = str(text or "").strip()
    if not text:
        raise VoiceError("empty_text")
    max_chars = int(settings.get("tts_max_chars") or 1500)
    if len(text) > max_chars:
        text = text[:max_chars]
    config = ProviderConfig.from_env()
    if not config.api_key:
        raise VoiceError("missing_api_key")

    body = json.dumps({
        "text": text,
        "voice_id": voice_id or settings.get("tts_voice") or "stella",
        "format": "wav",
    }, ensure_ascii=False).encode("utf-8")
    req = request.Request(
        _tools_url(config, "tts"),
        data=body,
        headers={
            "Authorization": f"Bearer {config.api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "audio/wav")
    except HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        raise VoiceError(f"tts_http_{exc.code}:{detail}") from None
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"tts_failed:{type(exc).__name__}:{str(exc)[:160]}") from None
    if not data:
        raise VoiceError("tts_empty_audio")
    return data
