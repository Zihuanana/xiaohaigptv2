"""微信公众号文章补充检索（关键词匹配 → 按需抓正文 → 证据 dict）。

定位：这是本地 RAG 之外的一条**补充证据**通道，不建索引、不改原生知识库。

流程：
  1. 懒加载 ``data/wechat_articles.jsonl``（2019–2026 全量 819 行 CSV 抓取；其中 usable 718 篇有正文；进程内单例）；
  2. ``match_articles(query)``：中文 bigram + 英文词 → 去停用词 → IDF 加权；
     标题命中权重高（1.0），正文命中权重低（0.30~0.45，按词频封顶），
     并用「覆盖度 + 总分 + 总信息量」三道阈值拒绝泛泛而谈的匹配；
  3. ``fetch_article(article)``：只有匹配到的文章才按 URL 在服务器端抓一次正文
     （urllib；UA/Referer；12s 超时）；解析微信 ``js_content`` /
     ``rich_media_content``；结果缓存 ``data/wechat_cache/<hash>.json``（24h）；
     抓取/解析/缓存任何异常都吞掉并回退到 JSONL 里的 ``text``；
  4. ``match_wechat_evidence(query)``：对外主入口。把命中文章转成可直接
     ``append`` 到 ``context["evidence"]`` 的 dict（不填 evidence_id，由调用方
     统一编号 S<n>），并按 query 的中文 bigram 相关度从全文里挑 ≤1400 字的节选。

几点约定（已核对现有代码）：
  * ``authority_tier`` 取 **official_guidance**：composition 没有枚举白名单，
    但 ``_source_label`` / ``official_claim_without_official_evidence`` 只认
    ``official_policy`` / ``official_guidance``；自造 "official_wechat" 会被
    降级成「待核实资料」。公众号推文是官方渠道的指导性信息而非红头文件，
    所以用既有的 official_guidance。
  * ``assertion_policy`` 取 **assert_if_current**（与 source_policy 给
    「学生手册/校历」这类官方指导的取值一致）；"citable" 并不是已有取值。
  * ``date_status`` 取 **document_date**（extractors 对带明确日期的官方指导
    文档即此值）；``ct`` 写入 ``published_at``，可被 build_freshness 识别。

依赖：标准库 only。所有网络访问只发生在 ``fetch_article`` 里，且可注入
``fetcher`` / ``cache_dir`` / ``now``，单测完全不依赖外网。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
import unicodedata
import urllib.request
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

__all__ = [
    "ARTICLES_FILE",
    "CACHE_DIR",
    "EXCERPT_CHAR_LIMIT",
    "tokenize_query",
    "match_articles",
    "fetch_article",
    "match_wechat_evidence",
    "llm_search_keywords",
    "extract_article_text",
    "select_relevant_excerpt",
    "stats",
    "reset_index_cache",
]


# ══════════════════════════════════════════════════════════════════════════
#  路径与常量
# ══════════════════════════════════════════════════════════════════════════

# src/campus_copilot/wechat_articles.py -> project root（campus-onboarding-copilot/）
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _env_path(name: str) -> Optional[Path]:
    value = os.environ.get(name, "").strip()
    return Path(value).expanduser() if value else None


_DEFAULT_DATA_DIR = _env_path("CAMPUS_WECHAT_DATA_DIR") or (_PROJECT_ROOT / "data")
ARTICLES_FILE: Path = _env_path("CAMPUS_WECHAT_ARTICLES_FILE") or (
    _DEFAULT_DATA_DIR / "wechat_articles.jsonl"
)
CACHE_DIR: Path = _env_path("CAMPUS_WECHAT_CACHE_DIR") or (_DEFAULT_DATA_DIR / "wechat_cache")

# 关键词匹配参数（2026-12-18 用原 507 篇真语料调过；2026-12-21 扩到 819 篇 CSV 全量，阈值沿用未改）。
TITLE_WEIGHT = 1.0             # 标题命中：1.0 × IDF
TEXT_MIN_WEIGHT = 0.30         # 正文只出现 1 次：0.30 × IDF（远低于标题）
TEXT_MAX_WEIGHT = 0.45         # 正文出现 ≥5 次：封顶 0.45 × IDF
TEXT_TF_SATURATION = 4         # 出现次数 (count-1)/4 → 1 后封顶
MIN_SCORE = 0.32               # 低于此分：不认（text 单词命中 0.30 会被拒）
MIN_COVERAGE = 0.50            # 查询里 IDF 加权 token 的覆盖率下限
MIN_TOTAL_IDF = 3.0            # 查询 token 总信息量下限（挡住「学生」这类泛词）
SHORT_TEXT_CHARS = 100         # 正文 <100 字：多为导航/海报废话，轻罚
MEDIUM_TEXT_CHARS = 200
SHORT_TEXT_FACTOR = 0.55
MEDIUM_TEXT_FACTOR = 0.80

# 证据节选
EXCERPT_CHAR_LIMIT = 1400
_EXCERPT_BLOCK_HARD_MAX = 320

# 抓取与缓存
FETCH_TIMEOUT_SECONDS = 12.0
CACHE_TTL_SECONDS = 24 * 60 * 60          # 抓取成功缓存 24h
FAILURE_CACHE_TTL_SECONDS = 30 * 60       # 失败也短暂缓存 30min，避免每次提问都白等 12s
MAX_RESPONSE_BYTES = 8_000_000             # 微信文章 HTML 常 4MB+，8MB 封顶
MIN_FETCHED_TEXT_CHARS = 20                # 抓到的正文短于此视为失败 → 回退 JSONL
MIN_EVIDENCE_CHARS = 40                    # 回退文本太短（纯导航）就不注入证据

_BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_REQUEST_HEADERS = {
    "User-Agent": _BROWSER_USER_AGENT,
    "Referer": "https://mp.weixin.qq.com/",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    "Connection": "close",
}


# ══════════════════════════════════════════════════════════════════════════
#  分词（中文 bigram + 英文词 + 停用词）
# ══════════════════════════════════════════════════════════════════════════

# 疑问/寒暄/通用词：整词删除后再切 bigram，避免生成「舍能」「业要」这类
# 跨停用词的垃圾 bigram（它们 df 高、IDF 高，会把排序带偏）。
# 顺序会影响结果（如「为什么」要先于「什么」删），下面会按长度降序处理。
_STOP_PHRASES: Tuple[str, ...] = tuple(sorted({
    "怎么样", "怎么", "怎样", "如何", "请问一下", "请问", "一下", "什么", "哪些",
    "哪个", "哪里", "哪儿", "在哪", "在哪里", "在哪儿", "多少", "是否", "能否",
    "可不可以", "可以", "需不需要", "需要", "应该", "有没有", "是不是", "为什么",
    "我们", "你们", "他们", "大家", "同学们", "同学", "老师", "学校", "学院", "大学",
    "今年", "今天", "明天", "昨天", "现在", "目前", "最近", "知道", "告诉我",
    "介绍", "说一下", "说说", "问一下", "想问", "想了解", "了解一下", "一个", "一些",
    "这个", "那个", "这些", "那些", "就是", "还是", "或者", "以及", "然后", "但是",
    "的话", "怎么办", "怎么评", "怎么选", "怎么弄", "能不能", "行不行", "好不好",
    "什么时候", "时候", "几点", "几号", "多久", "多长时间",
    # 与校园知识库无关的泛词/寒暄（避免「今天天气怎么样」命中「时之律」散文）
    "天气", "附近", "你好", "您好", "谢谢", "感谢", "再见", "拜拜",
}, key=lambda item: (-len(item), item)))

# 单个虚词/疑问字：只作为「断点」把查询切成词块，不会生成含它们的 bigram。
# 注意没有把 能/用/会/可/有/到/来/及/与/地/过/都/就 等容易组成实词的字放进来：
# 「智能」「用电」「报到」「参与」「了解」「就业」等关键词不能被拆坏。
_SPLIT_CHARS = set(
    "的了是吗呢吧呀啊嘛哦是在和或也很太又再把被让给对从去请问我你他她它这那哪什么怎如何几要"
)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_RE = re.compile(r"[a-z0-9][a-z0-9+#._-]*")
_ASCII_HAS_LETTER = re.compile(r"[a-z]")
_ASCII_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9+#._-]*$")
# 2026-12-21：全量语料跨 2019–2026 多年，年份（如「2024年招生简章」「2026届」）是强时效信号。
# 原来纯数字词一律丢弃 → 「2024年本科招生简章」只能靠「年本/本科/招生/简章」匹配，
# 会把 2022 年的简章排到第一。这里把 19xx/20xx 四位数作为 token 纳入（仍忽略 3D 之外的孤立数字）。
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")
_PUNCT_SPLIT_RE = re.compile(r"[^\w\u4e00-\u9fff]+")
_EN_STOP = {
    "the", "is", "are", "was", "were", "what", "how", "can", "do", "does", "did",
    "my", "me", "you", "your", "we", "our", "it", "this", "that", "these", "those",
    "of", "in", "on", "for", "to", "and", "or", "a", "an", "i", "about", "with",
    "at", "from", "be", "will", "should", "there", "any", "which", "where",
    "when", "who", "why", "please", "tell", "want", "know",
}


def _normalize(text: object) -> str:
    """NFKC + 小写（全角/半角统一，英文词大小写无关）。"""
    try:
        return unicodedata.normalize("NFKC", str(text or "")).lower()
    except Exception:
        return str(text or "").lower()


def tokenize_query(query: str) -> List[str]:
    """把自然问句切成可用于匹配的 token（去重、保序）。

    规则：
      1. 去多字停用词（按长度降序，替换成空格）；
      2. 英文/数字词：长度 ≥2 且至少含一个字母；过滤英文停用词；**19xx/20xx 四位年份单独保留**（2026-12-21 起）；
      3. 中文：去掉 _SPLIT_CHARS 里的虚词后，对每段长度 ≥2 的连续汉字取 bigram；
      4. 单字（如「评」「选」）丢弃，避免噪声。

    >>> tokenize_query("宿舍能用什么电器")
    ['宿舍', '舍能', '能用', '电器']   # 语料里没出现的 bigram 在 _query_terms 里会被丢掉
    >>> tokenize_query("转专业要什么条件")
    ['转专', '专业', '条件']
    >>> tokenize_query("今天天气怎么样")
    []
    """
    text = _normalize(query)
    tokens: List[str] = []
    for part in _PUNCT_SPLIT_RE.split(text):
        if not part:
            continue
        for phrase in _STOP_PHRASES:
            if phrase in part:
                part = part.replace(phrase, " ")
        for fragment in part.split():
            for word in _ASCII_RE.findall(fragment):
                if (
                    len(word) >= 2
                    and _ASCII_HAS_LETTER.search(word)
                    and word not in _EN_STOP
                ):
                    tokens.append(word)
                elif _YEAR_RE.match(word):
                    tokens.append(word)
            for run in _CJK_RE.findall(fragment):
                if any(ch in _SPLIT_CHARS for ch in run):
                    run = "".join(" " if ch in _SPLIT_CHARS else ch for ch in run)
                for piece in run.split():
                    if len(piece) < 2:
                        continue
                    for i in range(len(piece) - 1):
                        tokens.append(piece[i:i + 2])
    # 去重保序
    seen = set()
    unique: List[str] = []
    for token in tokens:
        if token not in seen:
            seen.add(token)
            unique.append(token)
    return unique


def _is_ascii_token(token: str) -> bool:
    return bool(_ASCII_TOKEN_RE.match(token or ""))


def _compile_ascii_pattern(token: str) -> "re.Pattern[str]":
    return re.compile(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])")


def _count_token(token: str, text: str) -> int:
    """统计 token 在已 lower 的文本中出现次数；英文按词边界，中文按子串。"""
    if not token or not text:
        return 0
    if _is_ascii_token(token):
        return len(_compile_ascii_pattern(token).findall(text))
    return text.count(token)


def _contains_token(token: str, text: str) -> bool:
    if not token or not text:
        return False
    if _is_ascii_token(token):
        return bool(_compile_ascii_pattern(token).search(text))
    return token in text


# ══════════════════════════════════════════════════════════════════════════
#  懒加载单例索引（JSONL → 内存；df 按需算 + 缓存）
# ══════════════════════════════════════════════════════════════════════════


class _ArticleIndex:
    """全量公众号文章的只读内存索引（title/text 已 normalize；只收 usable 记录）。"""

    def __init__(self, rows: List[Dict[str, object]]):
        self.rows = rows
        self.n = len(rows)
        self.titles = [_normalize(row.get("title")) for row in rows]
        self.texts = [_normalize(row.get("text")) for row in rows]
        self.lengths = [len(str(row.get("text") or "").strip()) for row in rows]
        self.by_url: Dict[str, Dict[str, object]] = {
            str(row.get("url") or ""): row for row in rows if row.get("url")
        }
        self._df_cache: Dict[str, int] = {}

    @classmethod
    def load(cls, path: Path) -> "_ArticleIndex":
        rows: List[Dict[str, object]] = []
        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(record, dict):
                        # 2026-12-21：819 行全量 CSV 里含无正文记录（图片海报 41 + 已删除/失效 60），
                        # 只把 usable=True 的记录放进检索索引；历史 507 数据无此字段，默认收录。
                        if record.get("usable") is False:
                            continue
                        rows.append(record)
        except Exception:
            # 数据文件缺失/不可读：返回空索引，调用方按「无命中」处理
            rows = []
        return cls(rows)

    def df(self, token: str) -> int:
        """含该 token 的文章数（标题或正文命中即算），带缓存。"""
        cached = self._df_cache.get(token)
        if cached is not None:
            return cached
        if _is_ascii_token(token):
            pattern = _compile_ascii_pattern(token)
            count = sum(
                1
                for i in range(self.n)
                if pattern.search(self.titles[i]) or pattern.search(self.texts[i])
            )
        else:
            count = sum(
                1
                for i in range(self.n)
                if token in self.titles[i] or token in self.texts[i]
            )
        self._df_cache[token] = count
        return count

    def title_has(self, index: int, token: str) -> bool:
        return _contains_token(token, self.titles[index])

    def text_has(self, index: int, token: str) -> bool:
        return _contains_token(token, self.texts[index])

    def text_count(self, index: int, token: str) -> int:
        return _count_token(token, self.texts[index])

    def fallback_text(self, article: Dict[str, object]) -> str:
        text = article.get("text")
        if isinstance(text, str) and text.strip():
            return text.strip()
        url = str(article.get("url") or "").strip()
        row = self.by_url.get(url) if url else None
        if row is not None:
            return str(row.get("text") or "").strip()
        return ""


_INDEX_LOCK = threading.Lock()
_INDEX: Optional[_ArticleIndex] = None
_INDEX_SIGNATURE: Optional[Tuple[str, int, int]] = None


def _path_signature(path: Path) -> Tuple[str, int, int]:
    """(绝对路径, mtime_ns, size)：数据文件被替换时自动失效旧单例。"""
    try:
        resolved = Path(path).expanduser().resolve()
        stat = resolved.stat()
        return (str(resolved), int(stat.st_mtime_ns), int(stat.st_size))
    except Exception:
        return (str(path), 0, 0)


def _article_index() -> _ArticleIndex:
    """懒加载 + 进程内单例（threading.Lock 双检）。"""
    global _INDEX, _INDEX_SIGNATURE
    signature = _path_signature(Path(ARTICLES_FILE))
    if _INDEX is not None and _INDEX_SIGNATURE == signature:
        return _INDEX
    with _INDEX_LOCK:
        if _INDEX is None or _INDEX_SIGNATURE != signature:
            _INDEX = _ArticleIndex.load(Path(ARTICLES_FILE))
            _INDEX_SIGNATURE = signature
        return _INDEX


def reset_index_cache() -> None:
    """清掉内存里的文章索引（调试/测试用；不动磁盘缓存）。"""
    global _INDEX, _INDEX_SIGNATURE
    with _INDEX_LOCK:
        _INDEX = None
        _INDEX_SIGNATURE = None


# ══════════════════════════════════════════════════════════════════════════
#  关键词匹配
# ══════════════════════════════════════════════════════════════════════════


def _idf(total_docs: int, df: int) -> float:
    """平滑 IDF：df=1 约 6.5，df=N（全语料都有）约 1.0。"""
    return math.log((total_docs + 1) / (df + 1)) + 1.0


def _query_terms(index: _ArticleIndex, query: str) -> List[Tuple[str, float]]:
    """查询 token + 权重；语料里从没出现过的 token（多为切错的 bigram）不计入。"""
    terms: List[Tuple[str, float]] = []
    for token in tokenize_query(query):
        df = index.df(token)
        if df > 0:
            terms.append((token, _idf(index.n, df)))
    return terms


def _text_length_factor(text_chars: int) -> float:
    """正文过短惩罚：JSONL 里 0~几十字的条目多是导航/海报（如「军训进行时」只剩
    「视频/小程序/赞」），不应排在真正有内容的文章前；若服务器抓到正文则不受此限
    （但匹配阶段先按 JSONL 文本排序，拿到正文后不再重排）。"""
    if text_chars < SHORT_TEXT_CHARS:
        return SHORT_TEXT_FACTOR
    if text_chars < MEDIUM_TEXT_CHARS:
        return MEDIUM_TEXT_FACTOR
    return 1.0


def _recency_key(ct: object) -> int:
    """把 'YYYY-MM-DD HH:MM' 转成 YYYYMMDD 整数，用于同分时「新的在前」。"""
    match = re.match(r"\s*(20\d{2})\D+(\d{1,2})\D+(\d{1,2})", str(ct or ""))
    if not match:
        return 0
    try:
        return int(f"{int(match.group(1)):04d}{int(match.group(2)):02d}{int(match.group(3)):02d}")
    except Exception:
        return 0


def _article_id(article: Dict[str, object]) -> str:
    raw = str(article.get("url") or "").strip() or ("title:" + str(article.get("title") or ""))
    return "wx_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _rank_articles(
    index: _ArticleIndex, terms: List[Tuple[str, float]], limit: int
) -> List[Dict[str, object]]:
    total_idf = sum(weight for _token, weight in terms)
    if total_idf < MIN_TOTAL_IDF:
        return []
    ranked: List[Tuple[float, float, int, int, List[str], List[str], float]] = []
    for i in range(index.n):
        title_hits: List[str] = []
        text_hits: List[str] = []
        title_weight = 0.0
        text_weight = 0.0
        matched_idf = 0.0
        for token, weight in terms:
            if index.title_has(i, token):
                title_hits.append(token)
                title_weight += TITLE_WEIGHT * weight
                matched_idf += weight
            elif index.text_has(i, token):
                count = index.text_count(i, token)
                tf_factor = TEXT_MIN_WEIGHT + (TEXT_MAX_WEIGHT - TEXT_MIN_WEIGHT) * min(
                    1.0, max(0, count - 1) / float(TEXT_TF_SATURATION)
                )
                text_weight += tf_factor * weight
                matched_idf += weight
                text_hits.append(token)
        if not title_hits and not text_hits:
            continue
        coverage = matched_idf / total_idf
        if coverage < MIN_COVERAGE:
            continue
        raw_score = (title_weight + text_weight) / total_idf
        score = raw_score * _text_length_factor(index.lengths[i])
        if score < MIN_SCORE:
            continue
        ranked.append((score, coverage, _recency_key(index.rows[i].get("ct")), i,
                       title_hits, text_hits, raw_score))
    # 同分：覆盖度高者优先 → 发布时间新者优先 → 语料顺序靠前者优先
    ranked.sort(key=lambda item: (-round(item[0], 6), -round(item[1], 6), -item[2], item[3]))
    results: List[Dict[str, object]] = []
    for score, coverage, _recency, i, title_hits, text_hits, raw_score in ranked[:limit]:
        result: Dict[str, object] = dict(index.rows[i])
        result.update({
            "id": _article_id(result),
            "url": str(result.get("url") or ""),
            "title": str(result.get("title") or ""),
            "ct": str(result.get("ct") or ""),
            "published_at": str(result.get("ct") or ""),
            "score": round(score, 4),
            "raw_score": round(raw_score, 4),
            "coverage": round(coverage, 4),
            "title_hits": title_hits,
            "text_hits": text_hits,
            "matched_terms": title_hits + [t for t in text_hits if t not in title_hits],
            "text_chars": index.lengths[i],
            "retrieval_origin": "wechat_article",
        })
        results.append(result)
    return results


def match_articles(query: str, limit: int = 2) -> List[Dict[str, object]]:
    """关键词匹配公众号文章。永不抛异常，未达阈值返回 []。

    排序分 = (1.0×IDF[标题命中] + 0.30~0.45×IDF[正文命中，按词频]) / 查询总 IDF，
    再乘「正文过短惩罚」（<100 字 ×0.55；<200 字 ×0.80）。
    通过条件（三道同时满足）：
      * 覆盖度 coverage ≥ 0.50（查询里 IDF 加权 token 至少一半被这篇覆盖）
      * 总分 score ≥ 0.32
      * 查询 token 的总 IDF ≥ 3.0（挡住「学生」这类泛词，也挡住 OOV 噪声）
    返回字段：id / url / title / ct / published_at / score / raw_score / coverage /
    title_hits / text_hits / matched_terms / text_chars + 原始 JSONL 字段（含 text）。
    """
    try:
        if not isinstance(query, str) or not query.strip():
            return []
        try:
            limit_int = int(limit)
        except Exception:
            limit_int = 2
        limit_int = max(0, min(limit_int, 10))
        if limit_int == 0:
            return []
        index = _article_index()
        if index.n == 0:
            return []
        terms = _query_terms(index, query)
        if not terms:
            return []
        return _rank_articles(index, terms, limit_int)
    except Exception:
        return []


# ══════════════════════════════════════════════════════════════════════════
#  微信正文解析（stdlib HTMLParser）
# ══════════════════════════════════════════════════════════════════════════

_VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "header", "footer", "aside", "main",
    "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "dl", "dt", "dd",
    "tr", "table", "blockquote", "figure", "figcaption", "pre", "hr", "br",
}
_SKIP_TAGS = {"script", "style", "noscript", "svg", "canvas", "template", "iframe", "mpvoice", "mpvideo"}


class _WeChatContentParser(HTMLParser):
    """只取微信正文容器（id=js_content 或 class 含 rich_media_content）的文字。

    正则抓 HTML 不可靠：正文里有嵌套 div / 属性顺序不固定 / 符号实体；这里用
    HTMLParser 做深度计数，只采集目标容器内的数据，并跳过 script/style 等。
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._depth = 0
        self._capture_depth: Optional[int] = None
        self._skip_depth: Optional[int] = None
        self._found = False

    @staticmethod
    def _is_target(attrs: Dict[str, str]) -> bool:
        if (attrs.get("id") or "").strip() == "js_content":
            return True
        classes = (attrs.get("class") or "").split()
        return "rich_media_content" in classes

    def _capturing(self) -> bool:
        return self._capture_depth is not None and self._skip_depth is None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = (tag or "").lower()
        attrs_map = {str(k).lower(): str(v or "") for k, v in attrs}
        if tag in _VOID_TAGS:
            if self._capturing() and tag in _BLOCK_TAGS:
                self.parts.append("\n")
            return
        self._depth += 1
        if self._capture_depth is None and not self._found and self._is_target(attrs_map):
            self._found = True
            self._capture_depth = self._depth
            self.parts.append("\n")
        elif self._skip_depth is None and self._capture_depth is not None and tag in _SKIP_TAGS:
            self._skip_depth = self._depth
        if self._capturing() and tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        # <br/>、<img/> 这类自闭合标签不能改变深度（HTMLParser 默认会分别调
        # handle_starttag + handle_endtag，对 void 标签无碍；这里统一按 void 处理）。
        self.handle_starttag(tag, attrs)
        if (tag or "").lower() not in _VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = (tag or "").lower()
        if tag in _VOID_TAGS or self._depth <= 0:
            return
        if self._capture_depth == self._depth:
            if tag in _BLOCK_TAGS:
                self.parts.append("\n")
            self._capture_depth = None
        elif self._skip_depth == self._depth:
            self._skip_depth = None
        elif self._capturing() and tag in _BLOCK_TAGS:
            self.parts.append("\n")
        self._depth -= 1

    def handle_data(self, data: str) -> None:
        if data and self._capturing():
            self.parts.append(data)


def _clean_multiline_text(text: str) -> str:
    """零宽字符/不换行空格清理 + 每行压空格 + 去空行（保留段落换行）。"""
    value = str(text or "")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("\xa0", " ").replace("\u3000", " ")
    for ch in ("\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"):
        value = value.replace(ch, "")
    lines: List[str] = []
    for line in value.split("\n"):
        line = re.sub(r"[ \t\u3000]+", " ", line).strip()
        if line:
            lines.append(line)
    return "\n".join(lines).strip()


def extract_article_text(html: object) -> str:
    """从微信文章 HTML 里抽正文纯文本；找不到 js_content/rich_media_content 返回 ""。"""
    if not isinstance(html, str) or not html.strip():
        return ""
    parser = _WeChatContentParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        # HTML 畸形时，已经解析出的部分仍可用
        pass
    return _clean_multiline_text("".join(parser.parts))


# ══════════════════════════════════════════════════════════════════════════
#  抓取 + 磁盘缓存
# ══════════════════════════════════════════════════════════════════════════


def _http_get(url: str) -> str:
    """服务器端 GET 一次微信文章 HTML（返回 str；异常由上层捕获）。

    注：AGENTS.md 记载「本机 IP 抓 mp.weixin.qq.com 可能拿到环境异常验证页，
    必须服务器抓」；本机实测 2026-12-18 可直连 200（4.1MB），但验证页没有
    js_content，抽取会返回空 → 自动回退 JSONL 文本，不会注入验证页垃圾。
    """
    parsed = urlparse(str(url or ""))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("unsupported_url")
    request = urllib.request.Request(url, headers=_REQUEST_HEADERS, method="GET")
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
        raw = response.read(MAX_RESPONSE_BYTES)
        charset = None
        try:
            charset = response.headers.get_content_charset()
        except Exception:
            charset = None
    if not raw:
        return ""
    encoding = (charset or "utf-8").lower()
    try:
        return raw.decode(encoding, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def _iso_from_timestamp(value: float) -> str:
    try:
        return datetime.fromtimestamp(value).astimezone().isoformat(timespec="seconds")
    except Exception:
        return ""


def _timestamp_from_iso(value: object) -> Optional[float]:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.astimezone()
        return parsed.timestamp()
    except Exception:
        return None


def _cache_file_for(cache_dir: Path, article: Dict[str, object]) -> Path:
    return cache_dir / (_article_id(article) + ".json")


def _read_cache(path: Path) -> Optional[Dict[str, object]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            record = json.load(handle)
        return record if isinstance(record, dict) else None
    except Exception:
        return None


def _write_cache(path: Path, record: Dict[str, object]) -> None:
    """写缓存（自动建目录；临时文件 + os.replace；任何异常吞掉）。"""
    tmp_path: Optional[Path] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(
            f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump(record, handle, ensure_ascii=False)
        os.replace(tmp_path, path)
        tmp_path = None
    except Exception:
        pass
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except Exception:
                pass


def _cache_age_seconds(record: Dict[str, object], now: float) -> float:
    fetched_ts = record.get("fetched_ts")
    if isinstance(fetched_ts, (int, float)):
        try:
            return float(now) - float(fetched_ts)
        except Exception:
            return float("inf")
    parsed = _timestamp_from_iso(record.get("fetched_at"))
    if parsed is not None:
        return float(now) - parsed
    return float("inf")


def _fallback_text_for(article: Dict[str, object]) -> str:
    """JSONL 原始 text（article 没带 text 时按 url 回查索引）。"""
    try:
        index = _article_index()
        return index.fallback_text(article)
    except Exception:
        try:
            return str(article.get("text") or "").strip()
        except Exception:
            return ""


def _fetch_core(
    article: Dict[str, object],
    force: bool,
    fetcher: Optional[Callable[[str], str]],
    cache_dir: Optional[object],
    now: float,
) -> Tuple[str, str]:
    """返回 (text, origin)；origin ∈ cache / cache_fallback / network / jsonl / none。

    这一步允许内部抛异常，由 fetch_article / match_wechat_evidence 兜底；
    但正常路径里网络、解析、缓存相关的异常都在这里被吞掉并回退 JSONL 文本。
    """
    url = str(article.get("url") or "").strip()
    fallback = _fallback_text_for(article)
    if not url:
        return fallback, ("jsonl" if fallback else "none")
    parsed_url = urlparse(url)
    if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
        # 只允许 http(s)，避免 file:// / data: 之类的 URL 被传入抓取层
        return fallback, ("jsonl" if fallback else "none")

    cache_root = Path(cache_dir) if cache_dir is not None else Path(CACHE_DIR)
    cache_path = _cache_file_for(cache_root, article)
    cached = None if force else _read_cache(cache_path)
    if cached is not None:
        age = _cache_age_seconds(cached, now)
        cached_text = str(cached.get("text") or "")
        if cached.get("ok") and cached_text.strip() and age < CACHE_TTL_SECONDS:
            return cached_text, "cache"
        if not cached.get("ok") and age < FAILURE_CACHE_TTL_SECONDS:
            return fallback, "cache_fallback"

    html = ""
    error = ""
    try:
        fetch_fn = fetcher if fetcher is not None else _http_get
        html = fetch_fn(url)
    except Exception as exc:
        error = f"{type(exc).__name__}: {str(exc)[:160]}"

    text = ""
    if not error:
        try:
            text = extract_article_text(html if isinstance(html, str) else "")
        except Exception as exc:
            error = f"extract:{type(exc).__name__}: {str(exc)[:120]}"
        if not error and len(text.strip()) < MIN_FETCHED_TEXT_CHARS:
            error = "empty_or_too_short_content"

    record: Dict[str, object] = {
        "version": 1,
        "id": _article_id(article),
        "url": url,
        "title": str(article.get("title") or ""),
        "fetched_at": _iso_from_timestamp(now),
        "fetched_ts": now,
    }
    if text and not error:
        record.update({"ok": True, "text": text, "chars": len(text), "error": None})
        _write_cache(cache_path, record)
        return text, "network"

    record.update({"ok": False, "text": "", "chars": 0, "error": error or "fetch_failed"})
    _write_cache(cache_path, record)
    return fallback, ("jsonl" if fallback else "none")


def fetch_article(
    article: Dict[str, object],
    force: bool = False,
    *,
    fetcher: Optional[Callable[[str], str]] = None,
    cache_dir: Optional[object] = None,
    now: Optional[float] = None,
) -> str:
    """按文章 URL 抓取一次正文并返回纯文本；失败回退 JSONL 的 ``text``。

    - 缓存：``<cache_dir>/<wx_hash>.json``，带 ``fetched_at`` / ``fetched_ts``；
      成功缓存 TTL 24h；失败也缓存 30min（防止每次提问都白等 12s 超时）；
    - ``force=True`` 跳过缓存读取、强制重抓（仍会写新缓存）；
    - ``fetcher(url) -> html`` / ``cache_dir`` / ``now`` 仅用于测试注入；
    - 任何异常都在本函数内吞掉 → 返回 JSONL text（或空串），**绝不抛出**。
    """
    fallback = ""
    try:
        if not isinstance(article, dict):
            return ""
        now_value = float(time.time() if now is None else now)
        text, _origin = _fetch_core(
            article, bool(force), fetcher=fetcher, cache_dir=cache_dir, now=now_value
        )
        return text
    except Exception:
        try:
            fallback = _fallback_text_for(article) if isinstance(article, dict) else ""
        except Exception:
            fallback = ""
        return fallback


# ══════════════════════════════════════════════════════════════════════════
#  证据节选（按 query bigram 相关度挑段落 + 上下文窗口，≤1400 字）
# ══════════════════════════════════════════════════════════════════════════


def _split_excerpt_blocks(text: str) -> List[str]:
    """把正文切成 ~300 字的块：先按行；长段按句号切；短行合并成块。"""
    paragraphs = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    units: List[str] = []
    hard_max = _EXCERPT_BLOCK_HARD_MAX
    for para in paragraphs:
        if len(para) <= hard_max:
            units.append(para)
            continue
        sentences = [s.strip() for s in re.split(r"(?<=[。！？!?；;])", para) if s.strip()]
        buffer = ""
        for sentence in sentences:
            while len(sentence) > hard_max:
                if buffer:
                    units.append(buffer)
                    buffer = ""
                units.append(sentence[:hard_max])
                sentence = sentence[hard_max:]
            if buffer and len(buffer) + len(sentence) > hard_max:
                units.append(buffer)
                buffer = sentence
            else:
                buffer += sentence
        if buffer:
            units.append(buffer)
    blocks: List[str] = []
    buffer = ""
    for unit in units:
        if buffer and len(buffer) + len(unit) + 1 > hard_max:
            blocks.append(buffer)
            buffer = unit
        else:
            buffer = f"{buffer}\n{unit}" if buffer else unit
    if buffer:
        blocks.append(buffer)
    return blocks


def _assemble_blocks(blocks: List[str], selected: Iterable[int]) -> str:
    """把选中的块按原文顺序拼接；非连续块之间用单独一行「……」标注断点。"""
    ordered = sorted(selected)
    if not ordered:
        return ""
    parts: List[str] = []
    previous = -2
    for i in ordered:
        if parts and i != previous + 1:
            parts.append("……")
        parts.append(blocks[i])
        previous = i
    text = "\n".join(parts)
    if ordered[0] > 0:
        text = "……\n" + text
    if ordered[-1] < len(blocks) - 1:
        text = text + "\n……"
    return text


def _clip_text(text: str, limit: int) -> str:
    """硬上限截断：尽量落在句末/行末，并补「…」。"""
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    cut = text[:max(0, limit - 1)]
    boundary = max(
        cut.rfind("。"), cut.rfind("！"), cut.rfind("？"),
        cut.rfind("；"), cut.rfind("\n"),
    )
    if boundary >= int(limit * 0.55):
        cut = cut[:boundary + 1].rstrip()
    return cut.rstrip() + "…"


def _select_excerpt(text: str, terms: List[Tuple[str, float]], limit: int) -> str:
    """用查询 token 的 IDF 加权命中给块打分，选相关块 + 邻接窗口，总长 ≤ limit。"""
    cleaned = _clean_multiline_text(text)
    if limit <= 0 or not cleaned:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    blocks = _split_excerpt_blocks(cleaned)
    if not blocks or not terms:
        return _clip_text(cleaned, limit)
    scored: List[Tuple[float, int]] = []
    for i, block in enumerate(blocks):
        low = block.lower()
        block_score = 0.0
        for token, weight in terms:
            count = _count_token(token, low)
            if count:
                block_score += weight * (1.0 + 0.35 * min(2, count - 1))
        scored.append((block_score, i))
    ranked = sorted(scored, key=lambda item: (-item[0], item[1]))
    if not ranked or ranked[0][0] <= 0:
        return _clip_text(cleaned, limit)

    selected: set = set()
    for block_score, anchor in ranked:
        if block_score <= 0:
            break
        # 先保 anchor 本身，再扩展前后各 2 块作为上下文（放得下才加）
        for offset in (0, -1, 1, -2, 2):
            j = anchor + offset
            if j < 0 or j >= len(blocks) or j in selected:
                continue
            trial = selected | {j}
            if len(_assemble_blocks(blocks, trial)) <= limit:
                selected = trial
    if not selected:
        return _clip_text(cleaned, limit)
    return _clip_text(_assemble_blocks(blocks, selected), limit)


def select_relevant_excerpt(text: str, query: str, limit: int = EXCERPT_CHAR_LIMIT) -> str:
    """对外：按 query 从全文挑 ≤limit 字的相关节选（永不抛异常）。"""
    try:
        cleaned = _clean_multiline_text(text)
        if not cleaned:
            return ""
        try:
            index = _article_index()
            terms = _query_terms(index, query)
        except Exception:
            terms = []
        return _select_excerpt(cleaned, terms, int(limit))
    except Exception:
        try:
            return _clip_text(_clean_multiline_text(str(text or "")), int(limit or 0))
        except Exception:
            return ""


# ══════════════════════════════════════════════════════════════════════════
#  对外主入口：匹配 → 抓正文 → 证据 dict
# ══════════════════════════════════════════════════════════════════════════


def _build_wechat_evidence(
    article: Dict[str, object], excerpt: str
) -> Dict[str, object]:
    """把一篇文章 + 节选转成 context_builder 能吃的 evidence dict（不含 evidence_id）。"""
    title = str(article.get("title") or "").strip()
    ct = str(article.get("ct") or "").strip()
    return {
        "title": f"公众号文章：{title}" if title else "公众号文章",
        "chunk_type": "wechat_article",
        # 用既有取值：composition 只把 official_policy/official_guidance 当官方材料；
        # 自造 official_wechat 会被降级成「待核实资料」并触发 official claim 警告。
        "authority_tier": "official_guidance",
        # 已有取值；公众号推文不是红头文件，带时效 → 「现行才可断言」。
        "assertion_policy": "assert_if_current",
        "page_number": None,
        "heading_path": title,
        "source_url": str(article.get("url") or ""),
        "file_path": None,
        "media_type": "link",
        "image_thumb": None,
        "tags": ["公众号文章"],
        "published_at": ct or None,
        "effective_from": None,
        "uploaded_at": None,
        "date_status": "document_date" if ct else "unknown",
        "student_level": None,
        "uncertainty": [],
        "text": excerpt,
        "retrieval_origin": "wechat_article",
        "score": article.get("score"),
        "matched_terms": list(article.get("matched_terms") or []),
        "wechat_article_id": article.get("id"),
    }


_KEYWORD_SYSTEM_PROMPT = """你是校园公众号文章库的检索助手。用户会用自然语言问校园/学院相关的问题。
请把问题提炼成 3~8 个适合在微信公众号推文标题和正文里做关键词匹配的检索词：
- 保留专有名词、活动名、年份、专业、部门、地点、时间（例如「2026」「保研」「共享课程」「白杨杯」）；
- 不要加「学院」「学校」「大学」这类会降低区分度的泛词；
- 可以补充 1~2 个常见同义/别称（如「综测/综合测评」「迎新/新生报到」）；
- 只输出 JSON：{"keywords":["词1","词2","词3"]}，不要解释、不要输出其它文字。
用户问题：{query}
"""


def llm_search_keywords(
    query: str,
    *,
    timeout: Optional[float] = None,
) -> List[str]:
    """LLM 协助检索（2.0.2）：把自然问句转成 3~8 个公众号关键词；失败返回 []。

    只在关键词匹配完全没有命中时由 chat.py 调用。只发送用户问题本身（不含网页
    内容/对话），调用 deepseek-flash（thinking disabled）做一次很短的 JSON 输出；
    不保存任何内容。任何异常都吞掉，绝不影响问答。
    """
    try:
        if not isinstance(query, str) or not query.strip():
            return []
        q = query.strip()[:600]
        try:
            from .composition import ProviderConfig, _extract_json
        except Exception:
            return []
        try:
            config = ProviderConfig.from_env()
        except Exception:
            return []
        if not getattr(config, "enabled", False):
            return []
        import json as _json
        from urllib import request as _urlrequest
        from urllib.error import HTTPError as _HTTPError

        body = _json.dumps({
            "model": config.model,
            "max_tokens": 300,
            "temperature": 0.0,
            "thinking": {"type": "disabled"},
            "messages": [
                {"role": "system", "content": _KEYWORD_SYSTEM_PROMPT.replace("{query}", q)},
                {"role": "user", "content": q},
            ],
        }, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if config.api_key:
            headers["Authorization"] = "Bearer " + config.api_key
        req = _urlrequest.Request(
            config.base_url.rstrip("/") + "/chat/completions",
            data=body, headers=headers, method="POST",
        )
        to = float(timeout if timeout is not None else min(15.0, float(getattr(config, "timeout_seconds", 30.0) or 30.0)))
        try:
            with _urlrequest.urlopen(req, timeout=to) as resp:
                data = _json.loads(resp.read().decode("utf-8"))
        except _HTTPError as exc:
            try:
                exc.read()
            except Exception:
                pass
            return []
        message = ((data.get("choices") or [{}])[0].get("message") or {})
        content = message.get("content") or ""
        if isinstance(content, list):
            content = "".join(str(x.get("text", "")) for x in content if isinstance(x, dict))
        parsed = _extract_json(str(content))
        raw = parsed.get("keywords") if isinstance(parsed, dict) else None
        if isinstance(raw, str):
            raw = [x for x in re.split(r"[,，、;；\s]+", raw) if x]
        if not isinstance(raw, list):
            return []
        out: List[str] = []
        for item in raw:
            if not isinstance(item, str):
                continue
            word = re.sub(r"\s+", " ", item).strip().strip('"\'')
            if 1 <= len(word) <= 24 and word not in out:
                out.append(word)
            if len(out) >= 8:
                break
        return out
    except Exception:
        return []


def match_wechat_evidence(
    query: str,
    limit: int = 2,
    *,
    fetcher: Optional[Callable[[str], str]] = None,
    cache_dir: Optional[object] = None,
    now: Optional[float] = None,
    force_fetch: bool = False,
) -> List[Dict[str, object]]:
    """**对外主入口**：匹配公众号文章 → 按需抓正文 → 返回可 append 的 evidence 列表。

    - 返回值**不含 evidence_id**（由调用方统一编号 S<n>）；
    - 字段对齐 ``context_builder.build_context_packet()`` 的 evidence 结构：
      title / chunk_type / authority_tier / assertion_policy / page_number /
      heading_path / source_url / file_path / media_type / image_thumb / tags /
      published_at / effective_from / uploaded_at / date_status / student_level /
      uncertainty / text / retrieval_origin / score（+ matched_terms、
      wechat_article_id 两个调试字段）；
    - text：优先抓到的正文，节选 ≤1400 字；抓取失败用 JSONL 文本截断；
    - 全函数 catch-all，任何异常返回 []；不联网的测试可注入 fetcher/cache_dir/now。
    """
    try:
        if not isinstance(query, str) or not query.strip():
            return []
        try:
            limit_int = int(limit)
        except Exception:
            limit_int = 2
        limit_int = max(0, min(limit_int, 5))
        if limit_int == 0:
            return []
        index = _article_index()
        if index.n == 0:
            return []
        # 多取几个候选：万一条目正文为空（JSONL 空 + 抓取失败）就顺延下一个。
        candidates = match_articles(query, min(limit_int * 2, 10))
        if not candidates:
            return []
        terms = _query_terms(index, query)
        now_value = float(time.time() if now is None else now)
        evidence: List[Dict[str, object]] = []
        for candidate in candidates:
            if len(evidence) >= limit_int:
                break
            try:
                full_text = fetch_article(
                    candidate,
                    force=bool(force_fetch),
                    fetcher=fetcher,
                    cache_dir=cache_dir,
                    now=now_value,
                )
                full_text = str(full_text or "").strip()
                if len(full_text) < MIN_EVIDENCE_CHARS:
                    continue
                excerpt = _select_excerpt(full_text, terms, EXCERPT_CHAR_LIMIT)
                if len(excerpt) < MIN_EVIDENCE_CHARS:
                    continue
                evidence.append(_build_wechat_evidence(candidate, excerpt))
            except Exception:
                # 单篇失败不影响其它候选；整个入口最后还有一层 catch-all
                continue
        return evidence
    except Exception:
        return []


# ══════════════════════════════════════════════════════════════════════════
#  调试
# ══════════════════════════════════════════════════════════════════════════


def stats() -> Dict[str, object]:
    """调试信息：数据量、命中阈值、缓存条目数等（永不抛异常）。"""
    info: Dict[str, object] = {
        "articles_file": str(ARTICLES_FILE),
        "cache_dir": str(CACHE_DIR),
        "excerpt_char_limit": EXCERPT_CHAR_LIMIT,
        "cache_ttl_seconds": CACHE_TTL_SECONDS,
        "failure_cache_ttl_seconds": FAILURE_CACHE_TTL_SECONDS,
        "thresholds": {
            "min_score": MIN_SCORE,
            "min_coverage": MIN_COVERAGE,
            "min_total_idf": MIN_TOTAL_IDF,
            "title_weight": TITLE_WEIGHT,
            "text_min_weight": TEXT_MIN_WEIGHT,
            "text_max_weight": TEXT_MAX_WEIGHT,
            "short_text_chars": SHORT_TEXT_CHARS,
            "short_text_factor": SHORT_TEXT_FACTOR,
            "medium_text_chars": MEDIUM_TEXT_CHARS,
            "medium_text_factor": MEDIUM_TEXT_FACTOR,
        },
    }
    try:
        index = _article_index()
        cts = [str(row.get("ct") or "").strip() for row in index.rows]
        cts = [ct for ct in cts if ct]
        info.update({
            "loaded": _INDEX is not None,
            "articles": index.n,
            "unique_urls": len(index.by_url),
            "nonempty_text": sum(1 for length in index.lengths if length > 0),
            "empty_text": sum(1 for length in index.lengths if length == 0),
            "dated": len(cts),
            "ct_min": min(cts) if cts else None,
            "ct_max": max(cts) if cts else None,
        })
        try:
            cache_root = Path(CACHE_DIR)
            info["cache_files"] = (
                sum(1 for _ in cache_root.glob("*.json")) if cache_root.is_dir() else 0
            )
        except Exception:
            info["cache_files"] = 0
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return info
