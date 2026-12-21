import json
import mimetypes
import re
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import quote, unquote, urlparse

from .config import (
    AUTO_POLL_SECONDS,
    DB_PATH,
    DIALOG_LOG_DIR,
    FILES_DIR,
    PROJECT_ROOT,
    QA_DIR,
    QRCODES_DIR,
    SITE_ROOT,
    describe_corpus,
    ensure_dirs,
    admin_token,
    load_env,
)
from .chat import GroundedChatService
from .composition import OpenAICompatibleComposer, ProviderConfig
from .context_builder import build_context_packet
from .retrieval import HybridRetriever
from .service import build_knowledge_base, corpus_stats, inject_knowledge
from . import senior


WEB_ROOT = PROJECT_ROOT / "web"
_MIME = mimetypes.MimeTypes()
_MIME.add_type("application/pdf", ".pdf")
_MIME.add_type("text/markdown", ".md")

# 2026-12-18：/api/chat（含 stream）要能带页面截图（data URL，base64 后几百 KB～2MB）；
# 其它接口仍用原来的 64KB 上限。
CHAT_JSON_MAX_BYTES = 4 * 1024 * 1024


def _build_once() -> Dict[str, object]:
    """Full/incremental index build; never raises (degraded mode instead)."""
    try:
        return build_knowledge_base(DB_PATH)
    except Exception as exc:  # pragma: no cover - defensive
        return {"status": "error", "detail": str(exc)}


class AppHandler(BaseHTTPRequestHandler):
    server_version = "XiaohaiGPT/1.0"
    retriever: Optional[HybridRetriever] = None
    chat: Optional[GroundedChatService] = None
    build_lock = threading.Lock()

    def _json(self, body: Dict[str, object], status: int = 200) -> None:
        payload = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()
        self.wfile.write(payload)

    def _static(self, path: Path, download: bool = False) -> None:
        if not path.is_file():
            self._json({"error": "not_found"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", _MIME.guess_type(str(path))[0] or "application/octet-stream")
        if download:
            # RFC 5987：中文文件名需 filename* 编码，否则 latin-1 header 会崩
            ascii_name = path.name.encode("ascii", "ignore").decode() or "download"
            encoded = quote(path.name)
            self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded}")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self, limit: int = 65536) -> Dict[str, object]:
        length = int(self.headers.get("Content-Length", "0"))
        if length > limit:
            raise ValueError("request_body_too_large")
        body = self.rfile.read(length).decode("utf-8") if length else ""
        return json.loads(body or "{}")

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = {k: v for k, v in (item.split("=", 1) for item in parsed.query.split("&") if "=" in item)}

        if path == "/api/health":
            self._json(self._health())
            return
        if path == "/api/model/check":
            self._json(self._model_check())
            return
        if path == "/api/corpus/stats":
            self._json(corpus_stats(DB_PATH))
            return
        if path == "/api/campus-map":
            # 2026-12：园区摆渡车线路图接口预留（Central Go Openmap）
            from .campus_map import campus_map_payload
            self._json(campus_map_payload())
            return
        if path.startswith("/api/chat-images/"):
            # 2026-12-19 v2 dev23：用户随聊天上传的图片（内容寻址文件，只允许 sha + 白名单后缀）
            from .chat_images import content_type, image_path
            img = image_path(unquote(path[len("/api/chat-images/"):]))
            if img is None:
                self._json({"error": "not_found"}, 404)
                return
            try:
                body = img.read_bytes()
            except OSError:
                self._json({"error": "not_found"}, 404)
                return
            self.send_response(200)
            self.send_header("Content-Type", content_type(img))
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "public, max-age=86400, immutable")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/senior/answers":
            try:
                self._json(senior.answers(query.get("device_id", "")))
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
            return
        if path == "/api/senior/pending":
            try:
                self._json(senior.pending(query.get("token", "")))
            except PermissionError:
                self._json({"error": "token_required"}, 401)
            return
        if path == "/api/logs":
            self._dialog_logs(query)
            return
        if path == "/api/logs/export":
            self._logs_export(query)
            return
        if path == "/api/sessions/stats":
            self._json(self._session_stats())
            return
        # 2026-12-18 v2 dev20：对话管理（网页端 / 插件端共用同一份对话列表）
        if path == "/api/conversations":
            from .conversations import list_conversations
            self._json({"ok": True, "items": list_conversations(limit=60)})
            return
        if path.startswith("/api/conversations/"):
            from .conversations import get_conversation
            sid = unquote(path[len("/api/conversations/"):]).strip("/")
            conv = get_conversation(sid)
            if not conv:
                self._json({"error": "not_found"}, 404)
                return
            self._json({"ok": True, "conversation": conv})
            return
        if path in {"/", "/index", "/index.html", "/xiaohaigpt", "/xiaohaigpt.html", "/admin", "/admin.html"}:
            # 美化 URL 支持无扩展名：/xiaohaigpt、/admin、/index 与带 .html 等价
            if path in {"/admin", "/admin.html"}:
                target = WEB_ROOT / "admin.html"
            else:
                has_chat = (WEB_ROOT / "xiaohaigpt.html").is_file()
                if path in {"/xiaohaigpt", "/xiaohaigpt.html"} and has_chat:
                    target = WEB_ROOT / "xiaohaigpt.html"
                elif path in {"/", "/index", "/index.html"} and has_chat:
                    target = WEB_ROOT / "xiaohaigpt.html"
                else:
                    target = WEB_ROOT / "index.html"
            if not target.is_file():
                self._json({"error": "index_missing"}, 404)
                return
            self._static(target)
            return
        if path.startswith("/static/"):
            self._static(WEB_ROOT / unquote(path.lstrip("/")))
            return
        if path.startswith("/logo/"):
            # 站点根 logo 目录（favicon/header/welcome 的 svg 图）
            rel = unquote(path[len("/logo/"):])
            self._static((SITE_ROOT / "logo" / rel).resolve())
            return
        if path.startswith("/fonts/"):
            # 站点根 fonts 目录（Google Sans / Oppo Sans 的 woff2）
            rel = unquote(path[len("/fonts/"):])
            self._static((SITE_ROOT / "fonts" / rel).resolve())
            return
        if path.startswith("/api/doc/"):
            # 2026-12-18 v2 dev10：文档任务产物下载（data/docs/<id>.docx，24h 清理）；dev19 起也支持 .md
            from .document_export import doc_file_path
            tail = path[len("/api/doc/"):].strip("/")
            fmt = "docx"
            if tail.endswith(".md"):
                tail = tail[:-3]
                fmt = "md"
            doc_path = doc_file_path(tail, fmt)
            if not doc_path:
                self._json({"error": "not_found"}, 404)
                return
            self._static(doc_path, download=True)
            return
        if path.startswith("/files/"):
            rel = unquote(path[len("/files/"):])
            target = (FILES_DIR / rel).resolve()
            # PDFs and images open inline (preview); other binaries download.
            inline_suffixes = {".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg"}
            self._static(target, download=target.suffix.lower() not in inline_suffixes)
            return
        if path.startswith("/qrcodes/"):
            rel = unquote(path[len("/qrcodes/"):])
            self._static((QRCODES_DIR / rel).resolve())
            return
        if path.startswith("/qa/"):
            # FAQ/markdown citations point here (e.g. /qa/新生常见问题.md);
            # md is served inline as text/markdown so it opens in the browser.
            rel = unquote(path[len("/qa/"):])
            self._static((QA_DIR / rel).resolve())
            return
        if path.startswith("/corpus/"):
            # v1.3：站点根目录 markdown（如「新生问答整理.md」）的 citation 打开用。
            # /corpus/新生问答整理.md → SITE_ROOT/新生问答整理.md（仅限 .md）。
            rel = unquote(path[len("/corpus/"):])
            target = (SITE_ROOT / rel).resolve()
            if target.suffix.lower() != ".md" or not str(target).startswith(str(SITE_ROOT.resolve())):
                self._json({"error": "not_found"}, 404)
                return
            self._static(target)
            return
        self._json({"error": "not_found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        early_path = urlparse(self.path).path
        if early_path == "/api/chat/stream":
            self._handle_chat_stream()
            return
        if early_path == "/api/asr":
            self._handle_asr()
            return
        if early_path == "/api/tts":
            self._handle_tts()
            return
        if early_path == "/api/extract/deadlines":
            self._handle_extract_deadlines()
            return
        if early_path == "/api/doc/generate":
            self._handle_doc_generate()
            return
        if early_path == "/api/doc/pdf":
            self._handle_doc_pdf()
            return
        if early_path == "/api/doc/scanlog":
            # 调试用：把扩展扫描本页 PDF 的结果写到 data/uploads/scanlog.json
            try:
                pld = self._read_json(limit=2 * 1024 * 1024)
                from .document_export import PDF_DIR as _PDF_DIR
                _PDF_DIR.mkdir(parents=True, exist_ok=True)
                (_PDF_DIR / "scanlog.json").write_text(json.dumps(pld, ensure_ascii=False, indent=1), encoding="utf-8")
                self._json({"ok": True})
            except Exception as exc:  # noqa: BLE001
                self._json({"ok": False, "detail": str(exc)[:200]}, 500)
            return
        try:
            payload = self._read_json(limit=(CHAT_JSON_MAX_BYTES if early_path == "/api/chat" else 65536))
            path = early_path

            if path == "/api/ingest":
                force = bool(payload.get("force", False))
                with self.build_lock:
                    result = build_knowledge_base(DB_PATH, force=force)
                self._refresh_services()
                self._json(result)
                return

            if path == "/api/kb/inject":
                # 知识库注入：SENIOR_ADMIN_TOKEN 鉴权 → 文本解析入库 → 增量重建
                if str(payload.get("token", "")) != admin_token():
                    self._json({"error": "token_required"}, 401)
                    return
                text = str(payload.get("text", ""))
                with self.build_lock:
                    result = inject_knowledge(text, DB_PATH)
                self._refresh_services()
                self._json(result)
                return

            if path == "/api/senior/ask":
                try:
                    self._json(senior.ask(
                        device_id=str(payload.get("device_id", "")),
                        question=str(payload.get("question", "")),
                        nickname=str(payload.get("nickname", "匿名")),
                    ))
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                return

            if path == "/api/senior/reply":
                try:
                    self._json(senior.reply(
                        token=str(payload.get("token", "")),
                        question_id=str(payload.get("question_id", "")),
                        text=str(payload.get("text", "")),
                        author=str(payload.get("author", "师哥师姐")),
                    ))
                except PermissionError:
                    self._json({"error": "token_required"}, 401)
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                except LookupError as exc:
                    self._json({"error": str(exc)}, 404)
                return

            if path == "/api/session/reset":
                session_id = str(payload.get("session_id") or "")
                if session_id and self.chat is not None:
                    self.chat.reset(session_id)
                self._json({"status": "ok", "session_id": session_id})
                return

            if path == "/api/session/clear":
                # T1：清空会话。带 session_id 只清该会话；不带则清全部。
                # 只清内存运行时（SessionStore），绝不触碰 data/logs/ 等持久化日志。
                session_id = str(payload.get("session_id") or "").strip()
                if self.chat is not None:
                    if session_id:
                        self.chat.reset(session_id)
                        cleared = session_id
                    else:
                        self.chat.sessions.clear_all()
                        cleared = "all"
                else:
                    cleared = session_id or "all"
                self._json({"status": "ok", "cleared": cleared})
                return

            # 2026-12-18 v2 dev20：对话管理 —— 手动删除某个会话（列表里点「删除」）
            if path == "/api/conversations/delete":
                try:
                    from .conversations import delete_conversation
                    sid = str(payload.get("id") or payload.get("session_id") or "").strip()
                    ok = delete_conversation(sid) if sid else False
                    if ok and self.chat is not None:
                        try:
                            self.chat.reset(sid)
                        except Exception:  # noqa: BLE001
                            pass
                    self._json({"ok": ok, "id": sid})
                except Exception:  # noqa: BLE001
                    self._json({"ok": False}, 500)
                return

            query = str(payload.get("query", "")).strip()
            # 2026-12-19 v2 dev23：允许只发图片（query 留空时补默认问句）
            try:
                from .chat_images import normalize_images
                image_inputs = normalize_images(payload.get("images"))
            except Exception:  # noqa: BLE001
                image_inputs = []
            if not query and image_inputs:
                query = "请看看这张图片"
            if not query:
                self._json({"error": "query_required"}, 400)
                return
            if len(query) > 500:
                self._json({"error": "query_too_long"}, 400)
                return
            top_k = max(1, min(int(payload.get("top_k", 6)), 10))
            if self.retriever is None:
                self._json({"error": "index_not_ready"}, 503)
                return
            if path == "/api/search":
                self._json(self.retriever.search(query, top_k, payload.get("profile") or {}))
            elif path == "/api/context":
                result = self.retriever.search(query, top_k, payload.get("profile") or {})
                self._json(build_context_packet(result))
            elif path == "/api/chat":
                assert self.chat is not None
                saved_images = []
                if image_inputs:
                    try:
                        from .chat_images import save_images
                        saved_images = save_images(image_inputs)
                    except Exception:  # noqa: BLE001
                        saved_images = []
                result = self.chat.ask(
                    query=query,
                    session_id=str(payload.get("session_id") or "") or None,
                    profile=payload.get("profile") or {},
                    top_k=top_k,
                    page_context=payload.get("page_context"),
                    images=image_inputs or None,
                )
                if saved_images:
                    result["user_images"] = [it["url"] for it in saved_images]
                self._record_conversation(result, payload.get("page_context"))
                self._json(result)
            else:
                self._json({"error": "not_found"}, 404)
        except ValueError as exc:
            self._json({"error": "invalid_request", "detail": str(exc)}, 400)
        except Exception:
            self._json({"error": "request_failed"}, 500)

    # ─────────────────────────────────────────────────────────────
    # 2026-12「全家桶」增量：SSE 流式对话 / 语音 ASR / 语音 TTS
    # ─────────────────────────────────────────────────────────────
    def _record_conversation(self, result: object, page_context: object) -> None:
        """对话管理（dev20）：把一次问答写入 data/conversations.json。失败静默，不影响问答。"""
        try:
            from .conversations import record_turn
            record_turn(result if isinstance(result, dict) else {}, page_context)
        except Exception:  # noqa: BLE001
            pass

    def _sse(self, event: str, data: object) -> None:
        chunk = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        self.wfile.write(chunk.encode("utf-8"))
        self.wfile.flush()

    def _handle_chat_stream(self) -> None:
        """POST /api/chat/stream —— SSE：phase / reasoning / result / error。

        请求体与 /api/chat 完全一致；最后的 result 事件就是 /api/chat 的返回对象，
        新增 reasoning（思维链全文）、reasoning_ms 等字段。
        """
        try:
            payload = self._read_json(limit=CHAT_JSON_MAX_BYTES)
        except ValueError as exc:
            self._json({"error": "invalid_request", "detail": str(exc)}, 400)
            return
        query = str(payload.get("query", "")).strip()
        # 2026-12-19 v2 dev23：允许只发图片（query 留空时补默认问句）
        try:
            from .chat_images import normalize_images, save_images
            image_inputs = normalize_images(payload.get("images"))
        except Exception:  # noqa: BLE001
            image_inputs = []
        if not query and image_inputs:
            query = "请看看这张图片"
        if not query:
            self._json({"error": "query_required"}, 400)
            return
        if len(query) > 500:
            self._json({"error": "query_too_long"}, 400)
            return
        try:
            top_k = max(1, min(int(payload.get("top_k", 6)), 10))
        except (TypeError, ValueError):
            top_k = 6
        if self.retriever is None or self.chat is None:
            self._json({"error": "index_not_ready"}, 503)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True

        def emit(event: str, data: Dict[str, object]) -> None:
            try:
                self._sse(event, data)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        try:
            saved_images = []
            if image_inputs:
                try:
                    saved_images = save_images(image_inputs)
                except Exception:  # noqa: BLE001
                    saved_images = []
            result = self.chat.ask(
                query=query,
                session_id=str(payload.get("session_id") or "") or None,
                profile=payload.get("profile") or {},
                top_k=top_k,
                emit=emit,
                page_context=payload.get("page_context"),
                images=image_inputs or None,
            )
            if saved_images:
                result["user_images"] = [it["url"] for it in saved_images]
            self._record_conversation(result, payload.get("page_context"))
            emit("result", result)
        except Exception as exc:  # noqa: BLE001 - SSE must end with an event, never a traceback
            try:
                self._sse("error", {"error": "request_failed",
                                    "detail": type(exc).__name__ + ": " + str(exc)[:200]})
            except OSError:
                pass

    def _read_body(self, limit: int) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise ValueError("bad_content_length") from None
        if length <= 0:
            raise ValueError("empty_body")
        if length > limit:
            raise ValueError("request_body_too_large")
        return self.rfile.read(length)

    def _handle_asr(self) -> None:
        """POST /api/asr —— 原始音频字节 → DeepSeek /v1/tools/asr → {text, duration_ms}。"""
        from .config import voice_settings
        from .voice import VoiceError, VoiceDisabled, transcribe

        try:
            settings = voice_settings()
            limit = int(settings.get("asr_max_bytes") or 8 * 1024 * 1024)
            audio = self._read_body(limit)
        except ValueError as exc:
            self._json({"error": str(exc)}, 400 if "large" not in str(exc) else 413)
            return
        ctype = (self.headers.get("Content-Type") or "audio/wav").split(";")[0].strip().lower()
        if "ogg" in ctype or "opus" in ctype:
            filename = "voice.ogg"
        elif "wav" in ctype:
            filename = "voice.wav"
        else:
            filename = "voice.bin"
        try:
            result = transcribe(audio, filename=filename, content_type=ctype or "audio/wav", timeout=120.0)
        except VoiceDisabled as exc:
            self._json({"error": "asr_disabled", "detail": str(exc)}, 503)
            return
        except VoiceError as exc:
            self._json({"error": "asr_failed", "detail": str(exc)[:300]}, 502)
            return
        except Exception as exc:  # noqa: BLE001
            self._json({"error": "asr_failed", "detail": type(exc).__name__}, 502)
            return
        self._json({"ok": True, **result})

    def _handle_tts(self) -> None:
        """POST /api/tts {text} → audio/wav（DeepSeek /v1/tools/tts 整段合成）。"""
        from .voice import VoiceError, VoiceDisabled, synthesize

        try:
            payload = self._read_json()
        except ValueError as exc:
            self._json({"error": "invalid_request", "detail": str(exc)}, 400)
            return
        text = str(payload.get("text") or "").strip()
        if not text:
            self._json({"error": "text_required"}, 400)
            return
        try:
            audio = synthesize(text, voice_id=str(payload.get("voice_id") or "") or None, timeout=120.0)
        except VoiceDisabled as exc:
            self._json({"error": "tts_disabled", "detail": str(exc)}, 503)
            return
        except VoiceError as exc:
            self._json({"error": "tts_failed", "detail": str(exc)[:300]}, 502)
            return
        except Exception as exc:  # noqa: BLE001
            self._json({"error": "tts_failed", "detail": type(exc).__name__}, 502)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(audio)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(audio)

    def _handle_doc_pdf(self) -> None:
        """POST /api/doc/pdf —— 接收扩展在页面上下文 fetch 来的 PDF（base64）→ 存盘 + pypdf 抽文本。

        2026-12-18 dev14：畅课页面「禁用下载」时，扩展仍在页面上下文里带 cookie fetch 到附件 blob；
        这里只做校验（%PDF 魔数）+ 存 data/uploads/<id>.pdf/.txt + 回页数/字数/预览。
        """
        try:
            payload = self._read_json(limit=150 * 1024 * 1024)
        except ValueError as exc:
            self._json({"error": "invalid_request", "detail": str(exc)}, 400)
            return
        try:
            from .document_export import ingest_pdf
            result = ingest_pdf(payload)
        except ValueError as exc:
            self._json({"error": "invalid_pdf_request", "detail": str(exc)}, 400)
            return
        except Exception as exc:  # noqa: BLE001
            self._json({"error": "pdf_ingest_failed", "detail": type(exc).__name__ + ": " + str(exc)[:200]}, 500)
            return
        self._json(result)

    def _handle_doc_generate(self) -> None:
        """POST /api/doc/generate —— 文档任务：回答 + 作业要求 → Word 文档（v2 dev10）。

        返回 {ok, id, title, filename, size, download_url, steps}；文件存 data/docs/<id>.docx，
        通过 GET /api/doc/<id> 下载（24h 后自动清理）。
        """
        try:
            payload = self._read_json(limit=2 * 1024 * 1024)
        except ValueError as exc:
            self._json({"error": "invalid_request", "detail": str(exc)}, 400)
            return
        try:
            from .document_export import generate_document
            result = generate_document(payload)
        except ValueError as exc:
            self._json({"error": "invalid_document_request", "detail": str(exc)}, 400)
            return
        except Exception as exc:  # noqa: BLE001
            self._json({"error": "doc_generate_failed", "detail": type(exc).__name__ + ": " + str(exc)[:200]}, 500)
            return
        self._json(result)

    def _handle_extract_deadlines(self) -> None:
        """POST /api/extract/deadlines —— 页面可见文本 → DDL / 考试待办（浏览器插件用）。

        只做抽取、不落库：待办由插件存 chrome.storage.local（本地、不上传）。
        """
        try:
            payload = self._read_json()
        except ValueError as exc:
            self._json({"error": "invalid_request", "detail": str(exc)}, 400)
            return
        try:
            from .page_tools import extract_deadlines
            result = extract_deadlines(payload.get("page_context"), kind=str(payload.get("kind") or "auto"))
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
            return
        except Exception as exc:  # noqa: BLE001
            self._json({"error": "extract_failed",
                        "detail": type(exc).__name__ + ": " + str(exc)[:200]}, 502)
            return
        self._json(result)

    def _model_check(self) -> Dict[str, object]:
        """Live LLM probe for the front-end status light (green/yellow/red).

        Makes one real minimal call (max_tokens=1) through the same
        OpenAICompatibleComposer path as /api/chat. Never raises: failures are
        returned as ok=false with a stable detail tag.
        """
        config = ProviderConfig.from_env()
        if not config.enabled:
            detail = (
                "missing_api_key"
                if config.requires_api_key and not config.api_key
                else "model_not_configured"
            )
            return {
                "ok": False,
                "composer": "extractive_fallback",
                "provider": config.provider,
                "model": config.model or None,
                "credential_configured": bool(config.api_key),
                "latency_ms": 0,
                "detail": detail,
            }
        ok, detail, latency_ms = OpenAICompatibleComposer(config).probe()
        return {
            "ok": ok,
            "composer": "openai_compatible",
            "provider": config.provider,
            "model": config.model,
            "credential_configured": bool(config.api_key),
            "latency_ms": latency_ms,
            "detail": detail,
        }

    def _health(self) -> Dict[str, object]:
        stats = corpus_stats(DB_PATH)
        composer_status = self.chat.status() if self.chat is not None else {"mode": "not_ready"}
        degraded = (
            not DB_PATH.exists()
            or (DB_PATH.exists() and stats.get("documents", 0) == 0)
            or not describe_corpus()["files_json_exists"]
        )
        degraded_reason = None
        if not describe_corpus()["files_json_exists"]:
            degraded_reason = "site_root_not_found"
        elif not DB_PATH.exists() or stats.get("documents", 0) == 0:
            degraded_reason = "index_not_built"
        last_build = None
        if DB_PATH.exists():
            try:
                from .db import connect
                conn = connect(DB_PATH)
                row = conn.execute("SELECT value FROM index_meta WHERE key='last_sync_at'").fetchone()
                conn.close()
                last_build = row["value"] if row else None
            except Exception:
                last_build = None
        return {
            "status": "ok" if not degraded else "degraded",
            "server_time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "database_ready": DB_PATH.exists(),
            "composer": composer_status,
            "corpus": {
                **describe_corpus(),
                **stats,
                "last_build_at": last_build,
                "degraded": degraded,
                "degraded_reason": degraded_reason,
            },
            "rag": {
                "auto_poll_seconds": AUTO_POLL_SECONDS,
                "incremental": True,
            },
            # 2026-12：前端按钮显隐 / 能力探测（思考、原生联网、语音、地图接口）
            "capabilities": self._capabilities(),
        }

    def _capabilities(self) -> Dict[str, object]:
        from .config import feature_flags
        try:
            return feature_flags()
        except Exception:  # pragma: no cover - defensive
            return {}

    def _refresh_services(self) -> None:
        # Update class-level services so all request instances and the poll
        # thread share the same retriever/chat after an ingest.
        AppHandler.retriever = HybridRetriever(DB_PATH)
        AppHandler.chat = GroundedChatService(AppHandler.retriever)

    def _session_stats(self) -> Dict[str, object]:
        """T2：管理面板会话状态（内存 SessionStore 只读统计）。"""
        if self.chat is None:
            return {"count": 0, "max_sessions": 0, "max_turns": 0, "last_updated_at": None}
        return self.chat.sessions.stats()

    def _dialog_logs(self, query: Dict[str, str]) -> None:
        """T2：对话日志列表 / 单文件内容（data/logs/ 只读，不做任何删除）。

        GET /api/logs          → {files:[{session_id, created_at, lines, size}], total}
        GET /api/logs?file=<id>→ {session_id, filename, content, lines, created_at}
        """
        file_param = query.get("file", "").strip()
        if file_param:
            name = file_param if file_param.endswith(".md") else f"{file_param}.md"
            # 仅允许 32 位 hex 会话 id 的 .md，杜绝路径穿越
            if not re.fullmatch(r"[0-9a-fA-F]{32}\.md", name):
                self._json({"error": "invalid_file"}, 400)
                return
            target = (DIALOG_LOG_DIR / name).resolve()
            if not str(target).startswith(str(DIALOG_LOG_DIR.resolve())) or not target.is_file():
                self._json({"error": "not_found"}, 404)
                return
            text = target.read_text(encoding="utf-8", errors="replace")
            self._json({
                "session_id": target.stem,
                "filename": name,
                "content": text,
                "lines": text.count("\n") + 1 if text else 0,
                "created_at": _log_created_at(text) or _iso_from_mtime(target),
            })
            return

        files = []
        for p in DIALOG_LOG_DIR.glob("*.md"):
            if not p.is_file():
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            files.append({
                "session_id": p.stem,
                "filename": p.name,
                "created_at": _log_created_at(text) or _iso_from_mtime(p),
                "lines": text.count("\n") + 1 if text else 0,
                "size": p.stat().st_size,
                "refusals": _count_log_refusals(text),
            })
        # 会话日志按时间倒序（最新在前）
        files.sort(key=lambda f: str(f.get("created_at") or ""), reverse=True)
        # 分页 + 按 session_id 过滤（T2.1）
        q = (query.get("q") or "").strip().lower()
        if q:
            files = [f for f in files if q in str(f.get("session_id") or "").lower()]
        try:
            page = max(1, int(query.get("page", "1") or "1"))
        except ValueError:
            page = 1
        try:
            page_size = min(100, max(1, int(query.get("page_size", "20") or "20")))
        except ValueError:
            page_size = 20
        total = len(files)
        pages = (total + page_size - 1) // page_size if page_size else 1
        start = (page - 1) * page_size
        self._json({
            "files": files[start:start + page_size],
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "dir": str(DIALOG_LOG_DIR),
        })

    def _logs_export(self, query: Dict[str, str]) -> None:
        """T2.1：导出全部会话日志。format=csv（列表）| json（含完整内容）。"""
        fmt = (query.get("format") or "csv").lower()
        files = []
        for p in DIALOG_LOG_DIR.glob("*.md"):
            if not p.is_file():
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            files.append({
                "session_id": p.stem,
                "created_at": _log_created_at(text) or _iso_from_mtime(p),
                "lines": text.count("\n") + 1 if text else 0,
                "size": p.stat().st_size,
                "refusals": _count_log_refusals(text),
                "content": text,
            })
        files.sort(key=lambda f: str(f.get("created_at") or ""), reverse=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        if fmt == "json":
            body = json.dumps(files, ensure_ascii=False, indent=1)
            self._download("application/json", f"dialog_logs_{ts}.json", body)
            return
        # 默认 CSV：会话列表
        import io
        import csv as csv_mod
        buf = io.StringIO()
        writer = csv_mod.writer(buf)
        writer.writerow(["session_id", "created_at", "lines", "refusals", "size_bytes"])
        for f in files:
            writer.writerow([f["session_id"], f["created_at"], f["lines"], f["refusals"], f["size"]])
        self._download("text/csv", f"dialog_logs_{ts}.csv", buf.getvalue())

    def _download(self, content_type: str, filename: str, body: str) -> None:
        payload = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        return


def _poll_loop() -> None:
    """Periodically detect site manifest changes and re-index incrementally."""
    last_signature = _manifest_signature()
    while True:
        time.sleep(AUTO_POLL_SECONDS)
        signature = _manifest_signature()
        if signature != last_signature:
            try:
                with AppHandler.build_lock:
                    result = build_knowledge_base(DB_PATH)
                AppHandler.retriever = HybridRetriever(DB_PATH)
                AppHandler.chat = GroundedChatService(AppHandler.retriever)
                print(f"[poll] re-indexed: {result.get('changed', 0)} changed, {result.get('added', 0)} added")
            except Exception as exc:
                print(f"[poll] re-index failed: {exc}")
            last_signature = signature


def _manifest_signature() -> str:
    import hashlib
    digest = hashlib.sha256()
    for path in (
        Path(str(SITE_ROOT)) / "files.json",
        Path(str(SITE_ROOT)) / "qrcodes.json",
        Path(str(SITE_ROOT)) / "新生问答整理.md",
    ):
        try:
            digest.update(path.read_bytes())
        except OSError:
            pass
    return digest.hexdigest()


def _log_created_at(text: str) -> Optional[str]:
    """从日志头部元信息解析创建时间（如「- 创建时间：2026-08-10T23:58:17」）。"""
    m = re.search(r"创建时间[：:]\s*([0-9T:.+\-]+)", text)
    return m.group(1) if m else None


def _iso_from_mtime(path: Path) -> str:
    """mtime 兜底：文件系统修改时间转 ISO（无秒以下精度）。"""
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(path.stat().st_mtime))


def _count_log_refusals(text: str) -> int:
    """统计日志中的拒答/未回答条数：metadata 里 answerable=false 或 judgment 为 refuse/need_web。"""
    n = 0
    for m in re.finditer(r"<!--\s*metadata:\s*(\{.*?\})\s*-->", text, re.S):
        try:
            meta = json.loads(m.group(1))
        except (ValueError, TypeError):
            continue
        if (not meta.get("answerable", True)) or meta.get("judgment") in ("refuse", "need_web"):
            n += 1
    return n


def serve(host: str = "127.0.0.1", port: int = 8000, auto_build: bool = True) -> None:
    load_env()
    ensure_dirs()

    if auto_build and not DB_PATH.exists():
        result = _build_once()
        print(f"[startup] index build: {result.get('status')} ({result.get('documents', 0)} docs, {result.get('chunks', 0)} chunks)")

    AppHandler.retriever = HybridRetriever(DB_PATH)
    AppHandler.chat = GroundedChatService(AppHandler.retriever)

    if AUTO_POLL_SECONDS > 0 and auto_build:
        threading.Thread(target=_poll_loop, daemon=True).start()
        print(f"[startup] auto re-index every {AUTO_POLL_SECONDS}s enabled")

    server = ThreadingHTTPServer((host, port), AppHandler)
    print(f"XiaohaiGPT running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
