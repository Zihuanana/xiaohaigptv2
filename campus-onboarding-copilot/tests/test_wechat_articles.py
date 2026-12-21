"""微信公众号文章补充检索（wechat_articles.py）的离线单测。

运行：
    PYTHONPATH=src python -m unittest discover -s tests -p 'test_wechat_articles.py'

所有 fetch 测试都注入假的 fetcher + 临时 cache_dir；不访问外网、不写项目 data/。
"""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from campus_copilot import wechat_articles as wx
from campus_copilot.context_builder import build_citation_metadata, build_context_packet


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = PROJECT_ROOT / "data" / "wechat_articles.jsonl"

# 与真实微信正文同构的最小样例：js_content / rich_media_content / 嵌套标签 /
# 实体 / script（必须跳过）/ 容器外的导航（必须不采）。
SAMPLE_HTML = """<!DOCTYPE html>
<html><head><title>测试文章</title></head><body>
<div class="rich_media_area_primary">
  <h1 class="rich_media_title">标题不应进入正文</h1>
  <div class="rich_media_content " id="js_content" style="visibility: hidden;">
    <p>第一段&nbsp;内容 &amp; 实体。</p>
    <section><p>第二段<br>换行之后</p></section>
    <script>var bad = "脚本不应出现";</script>
    <style>.x { color: red; }</style>
    <p>第三段 <strong>加粗</strong> 文本。</p>
    <p>第四段&#12290;</p>
  </div>
  <div class="rich_media_tool">点赞 / 在看 / 分享</div>
</div>
</body></html>
"""

SAMPLE_TEXT = (
    "第一段 内容 & 实体。\n第二段\n换行之后\n第三段 加粗 文本。\n第四段。"
)


def _article_html(body: str) -> str:
    return (
        '<!DOCTYPE html><html><body><div class="rich_media_content" id="js_content">'
        f"<p>{body}</p></div></body></html>"
    )


def _raise_fetcher(url: str) -> str:
    raise OSError("offline test: network disabled")


class WechatDataTest(unittest.TestCase):
    """数据拷贝 / 懒加载单例 / stats。"""

    def test_data_file_is_full_corpus_with_819_rows(self):
        # 2026-12-21：全量 819 行 CSV（2019-03-22 ~ 2026-12-09）抓取结果。
        self.assertEqual(wx.ARTICLES_FILE.resolve(), DATA_FILE.resolve())
        raw_lines = DATA_FILE.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(raw_lines), 819)
        rows = [json.loads(line) for line in raw_lines if line.strip()]
        self.assertEqual(len(rows), 819)
        self.assertEqual(len({row["url"] for row in rows}), 817)  # 2 篇同一 URL 的重复行已标记 duplicate
        for row in rows:
            for field in ("url", "title", "ct", "text"):
                self.assertIn(field, row)
        self.assertEqual(sum(1 for row in rows if (row.get("text") or "").strip()), 718)
        self.assertEqual(sum(1 for row in rows if row.get("usable") is True), 716)
        self.assertEqual(sum(1 for row in rows if row.get("status") == "unavailable"), 59)
        # 本轮抓取不含 BOM
        self.assertFalse(DATA_FILE.read_bytes().startswith(b"\xef\xbb\xbf"))

    def test_lazy_singleton_is_loaded_once_and_thread_safe(self):
        wx.reset_index_cache()
        self.assertIsNone(wx._INDEX)
        with ThreadPoolExecutor(max_workers=8) as pool:
            indexes = list(pool.map(lambda _: wx._article_index(), range(16)))
        self.assertTrue(all(index is indexes[0] for index in indexes))
        self.assertIsNotNone(wx._INDEX)
        self.assertEqual(indexes[0].n, 716)
        self.assertIs(wx._article_index(), indexes[0])

    def test_stats_reports_counts_and_thresholds(self):
        info = wx.stats()
        self.assertEqual(info["articles"], 716)
        self.assertEqual(info["unique_urls"], 716)
        self.assertEqual(info["nonempty_text"], 716)
        self.assertEqual(info["empty_text"], 0)
        self.assertEqual(info["dated"], 716)
        self.assertEqual(info["ct_min"], "2019-03-22 15:13")
        self.assertEqual(info["ct_max"], "2026-12-09 11:07")
        self.assertEqual(info["thresholds"]["min_score"], wx.MIN_SCORE)
        self.assertEqual(info["thresholds"]["min_coverage"], wx.MIN_COVERAGE)
        self.assertEqual(info["thresholds"]["min_total_idf"], wx.MIN_TOTAL_IDF)
        self.assertTrue(str(info["cache_dir"]).endswith("wechat_cache"))


class TokenizerTest(unittest.TestCase):
    def test_stopwords_and_bigram(self):
        self.assertEqual(wx.tokenize_query("请问一下军训怎么安排"), ["军训", "安排"])
        self.assertEqual(wx.tokenize_query("转专业要什么条件"), ["转专", "专业", "条件"])
        self.assertEqual(wx.tokenize_query("奖学金怎么评"), ["奖学", "学金"])
        self.assertEqual(wx.tokenize_query("今天天气怎么样"), [])
        self.assertEqual(wx.tokenize_query("你好啊"), [])
        self.assertEqual(wx.tokenize_query(""), [])
        self.assertEqual(wx.tokenize_query(None), [])

    def test_chinese_bigrams_allow_meaningful_compounds(self):
        # 这些字不能当断点：智能 / 用电 / 报到 / 参与
        for token in ("智能", "用电", "报到", "参与"):
            self.assertIn(token, wx.tokenize_query(token + "相关"))
        self.assertIn("智能", wx.tokenize_query("智能专业"))
        self.assertIn("用电", wx.tokenize_query("用电安全"))
        self.assertIn("报到", wx.tokenize_query("报到流程"))
        self.assertIn("参与", wx.tokenize_query("参与活动"))

    def test_english_words_and_numeric_words(self):
        self.assertEqual(wx.tokenize_query("AI 专业怎么选"), ["ai", "专业"])
        self.assertEqual(wx.tokenize_query("3D打印"), ["3d", "打印"])
        # 2026-12-21：跨 2019–2026 的全量语料里年份是强时效信号 → 四位年份保留
        self.assertEqual(wx.tokenize_query("2026"), ["2026"])
        self.assertEqual(wx.tokenize_query("2024年本科招生简章"), ["2024", "年本", "本科", "科招", "招生", "生简", "简章"])
        self.assertEqual(wx.tokenize_query("what is the 3D printer"), ["3d", "printer"])

    def test_out_of_vocabulary_tokens_are_not_counted(self):
        index = wx._article_index()
        terms = wx._query_terms(index, "学生证丢了怎么办")
        self.assertEqual([token for token, _weight in terms], ["学生"])
        # 只有「学生」一个泛词：总 IDF 1.65 < 3.0 → 必须不命中
        self.assertEqual(wx.match_articles("学生证丢了怎么办"), [])
        self.assertEqual(wx._query_terms(index, "今天天气怎么样"), [])
        self.assertEqual(wx.match_articles("学校有哪些专业"), [])


class MatchArticlesTest(unittest.TestCase):
    """10 个真实自然问题 + 负例 + 边界。"""

    @classmethod
    def setUpClass(cls):
        wx.reset_index_cache()

    def test_dorm_electrical_appliances_matches_safety_tips(self):
        results = wx.match_articles("宿舍能用什么电器", limit=2)
        self.assertEqual(len(results), 2)
        top = results[0]
        self.assertEqual(top["title"], "请查收来自传小海的安全小贴士！")
        self.assertEqual(
            top["url"], "https://mp.weixin.qq.com/s/AKCsfjE_B1juyvJNTKp8vQ"
        )
        self.assertEqual(top["matched_terms"], ["宿舍", "电器"])
        self.assertEqual(top["title_hits"], [])
        self.assertIn("大功率电器", top["text"])
        self.assertAlmostEqual(top["score"], 0.405, places=3)
        self.assertGreaterEqual(top["score"], wx.MIN_SCORE)
        self.assertEqual(top["coverage"], 1.0)
        # 第二名也是安全提示类文章，不是随便一篇含「宿舍」的推文
        self.assertIn("安全", results[1]["title"])

    def test_military_training_returns_military_articles(self):
        results = wx.match_articles("军训", limit=2)
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertIn("军训", item["title"])
            self.assertEqual(item["score"], 1.0)
        # 全量语料下最新两篇：2026-09-29 收官稿、2026-09-22 军训进行时
        self.assertIn("军训圆满收官", results[0]["title"])
        self.assertIn("军训进行时", results[1]["title"])
        self.assertTrue(results[0]["ct"].startswith("2026"))
        self.assertTrue(results[1]["ct"].startswith("2026"))

    def test_scholarship_question(self):
        results = wx.match_articles("奖学金怎么评", limit=2)
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertIn("奖学金", item["text"])
        self.assertIn("发布会实录", results[0]["title"])
        self.assertTrue(any("研究生新生" in item["title"] for item in results))
        self.assertEqual(results[0]["matched_terms"], ["奖学", "学金"])

    def test_major_change_question_finds_admissions_faq(self):
        results = wx.match_articles("转专业要什么条件", limit=2)
        self.assertGreaterEqual(len(results), 1)
        top = results[0]
        self.assertIn("本科招生常见问题答疑", top["title"])
        self.assertIn("转专业", top["text"])
        self.assertIn("第二学期", top["text"])
        self.assertEqual(top["matched_terms"], ["转专", "专业", "条件"])
        self.assertEqual(top["coverage"], 1.0)

    def test_freshman_report_materials(self):
        results = wx.match_articles("新生报到要带什么材料", limit=2)
        self.assertEqual(len(results), 2)
        # 2025 与 2026 的「新生报到流程及迎新安排」都命中；2025 的正文词频略高先排
        for item in results:
            self.assertIn("新生报到流程", item["title"])
            self.assertIn("迎新季", item["title"])
        self.assertIn("材料", results[0]["matched_terms"])
        self.assertIn("材料", results[0]["text"])
        self.assertAlmostEqual(results[0]["score"], 0.873, places=3)

    def test_course_selection_prefers_newest(self):
        results = wx.match_articles("选课怎么选", limit=2)
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertIn("选课", item["title"])
            self.assertTrue(item["ct"].startswith("2026"))
            self.assertEqual(item["score"], 1.0)
        self.assertIn("秋季学期", results[0]["title"])
        self.assertIn("春季学期", results[1]["title"])

    def test_canteen_question_prefers_newest_guide(self):
        results = wx.match_articles("食堂在哪里", limit=2)
        self.assertEqual(len(results), 2)
        self.assertIn("2026迎新季", results[0]["title"])
        self.assertIn("2025迎新季", results[1]["title"])
        for item in results:
            self.assertIn("食堂", item["text"])
            self.assertEqual(item["score"], 0.45)

    def test_parcel_station_question(self):
        results = wx.match_articles("快递站在哪", limit=2)
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertIn("快递", item["text"])
            self.assertIn("快递", item["matched_terms"])
            self.assertIn("递站", item["matched_terms"])
        self.assertIn("园区新生指南", results[0]["title"])

    def test_club_recruitment(self):
        results = wx.match_articles("社团招新", limit=2)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["title"], "社团招新｜缺你一块！海南国际学院社团拼图计划邀你归位！")
        self.assertIn("团学招新", results[1]["title"])
        self.assertEqual(results[0]["score"], 1.0)
        self.assertGreater(results[1]["score"], wx.MIN_SCORE)

    def test_campus_card_recharge(self):
        results = wx.match_articles("校园卡怎么充值", limit=2)
        self.assertGreaterEqual(len(results), 1)
        self.assertIn("入学须知", results[0]["title"])
        self.assertIn("校园卡", results[0]["text"])
        self.assertIn("充值", results[0]["text"])
        self.assertEqual(results[0]["matched_terms"], ["校园", "园卡", "充值"])

    def test_postgraduate_recommendation_question(self):
        results = wx.match_articles("保研需要什么条件", limit=2)
        self.assertEqual(len(results), 2)
        self.assertIn("保研分享会", results[0]["title"])
        self.assertIn("本科招生常见问题答疑", results[1]["title"])

    def test_military_training_preparation_question(self):
        results = wx.match_articles("军训要准备什么", limit=2)
        self.assertEqual(len(results), 2)
        for item in results:
            self.assertIn("军训侧记", item["title"])
            self.assertIn("准备", item["matched_terms"])

    def test_off_topic_questions_return_empty(self):
        for question in (
            "今天天气怎么样",
            "如何做红烧肉",
            "学生证丢了怎么办",
            "英雄联盟怎么上分",
            "推荐一部好看的电影",
            "学校游泳池在哪里",
            "你好",
            "宿舍允许养猫吗",
            "学校附近有什么好玩的",
        ):
            with self.subTest(question=question):
                self.assertEqual(wx.match_articles(question), [])

    def test_limit_and_invalid_inputs(self):
        self.assertEqual(len(wx.match_articles("军训", limit=1)), 1)
        self.assertEqual(wx.match_articles("军训", limit=0), [])
        self.assertEqual(wx.match_articles("军训", limit=-3), [])
        self.assertEqual(wx.match_articles("", limit=2), [])
        self.assertEqual(wx.match_articles(None, limit=2), [])
        self.assertEqual(wx.match_articles(123, limit=2), [])
        self.assertEqual(len(wx.match_articles("军训", limit="bad")), 2)  # 回落默认 2
        # 非法/异常输入也不抛
        self.assertEqual(wx.match_articles(" " * 10), [])

    def test_results_sorted_and_unique(self):
        queries = (
            "宿舍能用什么电器", "军训", "转专业要什么条件", "新生报到要带什么材料",
            "食堂在哪里", "社团招新", "保研需要什么条件", "军训要准备什么",
        )
        for question in queries:
            results = wx.match_articles(question, limit=6)
            scores = [item["score"] for item in results]
            self.assertEqual(scores, sorted(scores, reverse=True), question)
            urls = [item["url"] for item in results]
            self.assertEqual(len(urls), len(set(urls)), question)
            for item in results:
                self.assertGreaterEqual(item["score"], wx.MIN_SCORE)
                self.assertGreaterEqual(item["coverage"], wx.MIN_COVERAGE)
                self.assertTrue(item["id"].startswith("wx_"))
                self.assertIn("published_at", item)
                self.assertIn("text", item)

    def test_lazy_singleton_loaded_by_match(self):
        wx.reset_index_cache()
        self.assertIsNone(wx._INDEX)
        self.assertIsInstance(wx.match_articles("军训", 1), list)
        self.assertIsNotNone(wx._INDEX)


class ExtractArticleTextTest(unittest.TestCase):
    def test_js_content_full_sample(self):
        text = wx.extract_article_text(SAMPLE_HTML)
        self.assertEqual(text, SAMPLE_TEXT)
        self.assertNotIn("脚本", text)
        self.assertNotIn("点赞", text)
        self.assertNotIn("标题不应", text)
        self.assertNotIn("<p>", text)

    def test_rich_media_content_class_only(self):
        html = '<div class="rich_media_content js_underline_content"><p>类名正文</p></div>'
        self.assertEqual(wx.extract_article_text(html), "类名正文")

    def test_no_content_container_returns_empty(self):
        page = "<html><body><p>环境异常，完成验证后即可访问</p></body></html>"
        self.assertEqual(wx.extract_article_text(page), "")
        self.assertEqual(wx.extract_article_text(""), "")
        self.assertEqual(wx.extract_article_text(None), "")
        self.assertEqual(wx.extract_article_text(123), "")

    def test_script_inside_content_is_skipped_but_other_text_kept(self):
        html = _article_html("正文一<script>alert(1)</script>正文二")
        text = wx.extract_article_text(html)
        self.assertIn("正文一", text)
        self.assertIn("正文二", text)
        self.assertNotIn("alert", text)

    def test_entities_are_decoded(self):
        html = _article_html("A &amp; B &lt;C&gt; &#20013;&#25991;")
        self.assertEqual(wx.extract_article_text(html), "A & B <C> 中文")


class FetchArticleTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache_dir = Path(self._tmp.name) / "nested" / "wechat_cache"
        self.article = {
            "id": "wx_test",
            "url": "https://mp.weixin.qq.com/s/test-article",
            "title": "测试文章",
            "ct": "2026-09-01 10:00",
            "text": "JSONL 原始回退正文：学生宿舍不使用大功率电器，离开宿舍前请切断电源。",
        }

    def _cache_record(self, article=None):
        path = wx._cache_file_for(self.cache_dir, article or self.article)
        return json.loads(path.read_text(encoding="utf-8"))

    def test_fetch_parses_html_writes_cache_and_reuses_it(self):
        calls = []

        def fetcher(url):
            calls.append(url)
            return SAMPLE_HTML

        text = wx.fetch_article(self.article, force=True, fetcher=fetcher,
                                cache_dir=self.cache_dir, now=1_000_000)
        self.assertEqual(text, SAMPLE_TEXT)
        self.assertEqual(calls, [self.article["url"]])
        self.assertTrue(self.cache_dir.is_dir())  # 缓存目录自动创建
        record = self._cache_record()
        self.assertTrue(record["ok"])
        self.assertEqual(record["text"], SAMPLE_TEXT)
        self.assertEqual(record["url"], self.article["url"])
        self.assertEqual(record["fetched_ts"], 1_000_000)
        self.assertIn("fetched_at", record)
        self.assertGreaterEqual(len(record["fetched_at"]), 19)

        # 24h 内：不再调用 fetcher
        text2 = wx.fetch_article(self.article, fetcher=_raise_fetcher,
                                 cache_dir=self.cache_dir, now=1_000_000 + 3600)
        self.assertEqual(text2, SAMPLE_TEXT)

    def test_force_bypasses_fresh_cache(self):
        calls = []

        def first(url):
            calls.append("first")
            return SAMPLE_HTML

        def second(url):
            calls.append("second")
            return _article_html("强制刷新后的新正文：学生宿舍可以使用台灯、电脑等电器，但不能使用大功率电器。")

        first_text = wx.fetch_article(self.article, fetcher=first,
                                      cache_dir=self.cache_dir, now=1_000_000)
        self.assertEqual(first_text, SAMPLE_TEXT)
        forced = wx.fetch_article(self.article, force=True, fetcher=second,
                                  cache_dir=self.cache_dir, now=1_000_000 + 5)
        self.assertIn("强制刷新后的新正文", forced)
        self.assertEqual(calls, ["first", "second"])
        self.assertIn("强制刷新后的新正文", self._cache_record()["text"])

    def test_ttl_expiry_tries_fetch_then_falls_back(self):
        wx.fetch_article(self.article, fetcher=lambda url: SAMPLE_HTML,
                         cache_dir=self.cache_dir, now=1_000_000)
        expired = 1_000_000 + wx.CACHE_TTL_SECONDS + 1
        calls = []

        def failing(url):
            calls.append(url)
            raise TimeoutError("timed out")

        fallback = wx.fetch_article(self.article, fetcher=failing,
                                    cache_dir=self.cache_dir, now=expired)
        self.assertEqual(fallback, self.article["text"])
        self.assertEqual(calls, [self.article["url"]])
        record = self._cache_record()
        self.assertFalse(record["ok"])
        self.assertIn("TimeoutError", record["error"])

        # 失败后 30min 内不重复请求网络（避免每次提问都等 12s 超时）
        again = wx.fetch_article(
            self.article,
            fetcher=lambda url: (_ for _ in ()).throw(AssertionError("should not fetch")),
            cache_dir=self.cache_dir,
            now=expired + 60,
        )
        self.assertEqual(again, self.article["text"])

        # 失败缓存过期后重试；这次成功
        recovered = wx.fetch_article(
            self.article, fetcher=lambda url: SAMPLE_HTML,
            cache_dir=self.cache_dir,
            now=expired + wx.FAILURE_CACHE_TTL_SECONDS + 1,
        )
        self.assertEqual(recovered, SAMPLE_TEXT)
        self.assertTrue(self._cache_record()["ok"])

    def test_validation_page_or_empty_content_falls_back(self):
        page = "<html><body><p>环境异常，完成验证后即可访问</p></body></html>"
        text = wx.fetch_article(self.article, fetcher=lambda url: page,
                                cache_dir=self.cache_dir, now=1_000_000)
        self.assertEqual(text, self.article["text"])
        record = self._cache_record()
        self.assertFalse(record["ok"])
        self.assertEqual(record["error"], "empty_or_too_short_content")

    def test_fetcher_exception_never_escapes(self):
        text = wx.fetch_article(self.article, fetcher=_raise_fetcher,
                                cache_dir=self.cache_dir, now=1_000_000)
        self.assertEqual(text, self.article["text"])

    def test_invalid_or_missing_url_does_not_call_fetcher(self):
        calls = []

        def fetcher(url):
            calls.append(url)
            return SAMPLE_HTML

        bad = dict(self.article, url="file:///C:/Windows/win.ini")
        self.assertEqual(
            wx.fetch_article(bad, fetcher=fetcher, cache_dir=self.cache_dir, now=1),
            bad["text"],
        )
        no_url = dict(self.article, url="")
        self.assertEqual(
            wx.fetch_article(no_url, fetcher=fetcher, cache_dir=self.cache_dir, now=1),
            no_url["text"],
        )
        self.assertEqual(calls, [])

    def test_corrupt_cache_is_ignored(self):
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = wx._cache_file_for(self.cache_dir, self.article)
        path.write_text("{not valid json", encoding="utf-8")
        text = wx.fetch_article(self.article, fetcher=lambda url: SAMPLE_HTML,
                                cache_dir=self.cache_dir, now=1_000_000)
        self.assertEqual(text, SAMPLE_TEXT)
        self.assertTrue(self._cache_record()["ok"])

    def test_bad_article_argument_returns_empty(self):
        self.assertEqual(wx.fetch_article(None), "")
        self.assertEqual(wx.fetch_article("not a dict"), "")
        self.assertEqual(wx.fetch_article({}), "")

    def test_article_without_text_uses_lookup_by_url(self):
        found = wx.match_articles("军训", limit=1)[0]
        text = wx.fetch_article(
            {"url": found["url"]},
            fetcher=_raise_fetcher,
            cache_dir=self.cache_dir,
            now=1_000_000,
        )
        self.assertIn("军训", text)
        self.assertGreater(len(text), 100)

    def test_different_urls_use_different_cache_files(self):
        other = dict(self.article, url="https://mp.weixin.qq.com/s/other-article")
        wx.fetch_article(self.article, fetcher=lambda url: SAMPLE_HTML,
                         cache_dir=self.cache_dir, now=1_000_000)
        wx.fetch_article(other, fetcher=lambda url: _article_html("另一篇正文"),
                         cache_dir=self.cache_dir, now=1_000_000)
        files = list(self.cache_dir.glob("*.json"))
        self.assertEqual(len(files), 2)


class ExcerptTest(unittest.TestCase):
    def test_short_text_is_cleaned_and_returned(self):
        self.assertEqual(
            wx.select_relevant_excerpt("短文本\n\n\n第二行  ", "军训", limit=1400),
            "短文本\n第二行",
        )
        self.assertEqual(wx.select_relevant_excerpt("", "军训"), "")
        self.assertEqual(wx.select_relevant_excerpt(None, "军训"), "")

    def test_relevant_paragraph_is_picked_from_long_text(self):
        paragraphs = [
            f"这是一段与问题无关的校园风景描写，主要讲述傍晚的操场和晚霞（第{i}段）。"
            for i in range(30)
        ]
        paragraphs[21] = (
            "入校后可以转专业吗？答：学校在大一、大二年级的第二学期开放转专业申请，"
            "并需符合相关限制条件。"
        )
        text = "\n".join(paragraphs)
        excerpt = wx.select_relevant_excerpt(text, "转专业要什么条件", limit=500)
        self.assertLessEqual(len(excerpt), 500)
        self.assertIn("转专业", excerpt)
        self.assertIn("第二学期", excerpt)
        # 不能只是「取前 500 字」——前 500 字里没有这段
        self.assertNotIn("转专业", text[:500])

    def test_real_long_article_excerpt_is_capped_at_1400(self):
        results = wx.match_articles("校园卡怎么充值", limit=1)
        self.assertEqual(len(results), 1)
        article = results[0]
        self.assertGreater(len(article["text"]), 4000)
        excerpt = wx.select_relevant_excerpt(article["text"], "校园卡怎么充值")
        self.assertLessEqual(len(excerpt), wx.EXCERPT_CHAR_LIMIT)
        self.assertIn("校园卡", excerpt)
        self.assertIn("充值", excerpt)

    def test_irrelevant_query_falls_back_to_prefix(self):
        text = "\n".join(f"第{i}段无关内容" for i in range(200))
        excerpt = wx.select_relevant_excerpt(text, "如何做红烧肉", limit=200)
        self.assertLessEqual(len(excerpt), 200)
        self.assertTrue(excerpt.startswith("第0段无关内容"))

    def test_excerpt_never_raises(self):
        self.assertIsInstance(wx.select_relevant_excerpt(12345, None), str)
        self.assertLessEqual(len(wx.select_relevant_excerpt("abc", "军训", limit=2)), 2)


class WechatEvidenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cache_dir = Path(self._tmp.name) / "wechat_cache"

    def test_evidence_shape_matches_context_builder(self):
        evidence = wx.match_wechat_evidence(
            "宿舍能用什么电器", 2,
            fetcher=_raise_fetcher, cache_dir=self.cache_dir, now=1_000_000,
        )
        self.assertEqual(len(evidence), 2)
        first = evidence[0]
        self.assertNotIn("evidence_id", first)  # 主线程统一编号 S<n>
        required = {
            "title", "chunk_type", "authority_tier", "assertion_policy", "page_number",
            "heading_path", "source_url", "file_path", "media_type", "image_thumb",
            "tags", "published_at", "effective_from", "uploaded_at", "date_status",
            "student_level", "uncertainty", "text", "retrieval_origin", "score",
        }
        self.assertTrue(required.issubset(first))
        self.assertEqual(first["title"], "公众号文章：请查收来自传小海的安全小贴士！")
        self.assertEqual(first["chunk_type"], "wechat_article")
        self.assertEqual(first["authority_tier"], "official_guidance")
        self.assertEqual(first["assertion_policy"], "assert_if_current")
        self.assertIsNone(first["page_number"])
        self.assertEqual(first["heading_path"], "请查收来自传小海的安全小贴士！")
        self.assertEqual(
            first["source_url"], "https://mp.weixin.qq.com/s/AKCsfjE_B1juyvJNTKp8vQ"
        )
        self.assertIsNone(first["file_path"])
        self.assertEqual(first["media_type"], "link")
        self.assertIsNone(first["image_thumb"])
        self.assertEqual(first["tags"], ["公众号文章"])
        self.assertEqual(first["published_at"], "2026-09-20 22:50")
        self.assertIsNone(first["effective_from"])
        self.assertIsNone(first["uploaded_at"])
        self.assertEqual(first["date_status"], "document_date")
        self.assertIsNone(first["student_level"])
        self.assertEqual(first["uncertainty"], [])
        self.assertEqual(first["retrieval_origin"], "wechat_article")
        self.assertLessEqual(len(first["text"]), wx.EXCERPT_CHAR_LIMIT)
        self.assertIn("大功率电器", first["text"])
        self.assertGreaterEqual(first["score"], wx.MIN_SCORE)
        self.assertEqual(first["matched_terms"], ["宿舍", "电器"])
        self.assertTrue(first["wechat_article_id"].startswith("wx_"))

    def test_evidence_appends_to_context_packet_and_citation_metadata(self):
        query = "宿舍能用什么电器"
        evidence = wx.match_wechat_evidence(
            query, 2, fetcher=_raise_fetcher, cache_dir=self.cache_dir, now=1_000_000
        )
        packet = build_context_packet({
            "query": query,
            "answerability": "supported_with_context",
            "results": evidence,
        })
        ids = [item["evidence_id"] for item in packet["evidence"]]
        self.assertEqual(ids, ["S1", "S2"])
        self.assertEqual(packet["evidence"][0]["text"], evidence[0]["text"])
        self.assertEqual(packet["freshness"]["order"], ["S1", "S2"])
        self.assertEqual(packet["freshness"]["items"]["S1"]["recency"], "2026-09")
        meta = build_citation_metadata(packet)
        self.assertEqual(meta["S1"]["type"], "link")
        self.assertEqual(meta["S1"]["url"], evidence[0]["source_url"])
        self.assertEqual(meta["S1"]["authority"], "official_guidance")
        self.assertIn("公众号文章", meta["S1"]["title"])

    def test_fetched_text_is_preferred_over_jsonl(self):
        fetched_marker = "抓取正文标记：学生宿舍可以使用台灯、电脑、充电宝等电器，但严禁使用大功率电器，离开宿舍前请切断电源。"
        evidence = wx.match_wechat_evidence(
            "宿舍能用什么电器", 1,
            fetcher=lambda url: _article_html(fetched_marker),
            cache_dir=self.cache_dir,
            now=1_000_000,
        )
        self.assertEqual(len(evidence), 1)
        self.assertIn("抓取正文标记", evidence[0]["text"])
        self.assertIn("大功率电器", evidence[0]["text"])
        files = list(self.cache_dir.glob("*.json"))
        self.assertEqual(len(files), 1)
        record = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertTrue(record["ok"])
        self.assertIn("抓取正文标记", record["text"])

    def test_fetch_failure_falls_back_to_jsonl_text(self):
        evidence = wx.match_wechat_evidence(
            "宿舍能用什么电器", 1,
            fetcher=_raise_fetcher, cache_dir=self.cache_dir, now=1_000_000,
        )
        self.assertEqual(len(evidence), 1)
        self.assertIn("大功率电器", evidence[0]["text"])  # 来自 JSONL 的 text
        self.assertLessEqual(len(evidence[0]["text"]), wx.EXCERPT_CHAR_LIMIT)

    def test_limit_and_no_match(self):
        self.assertEqual(
            len(wx.match_wechat_evidence("军训", 1, fetcher=_raise_fetcher,
                                         cache_dir=self.cache_dir, now=1)),
            1,
        )
        self.assertEqual(
            len(wx.match_wechat_evidence("军训", 2, fetcher=_raise_fetcher,
                                         cache_dir=self.cache_dir, now=1)),
            2,
        )
        for question in ("今天天气怎么样", "如何做红烧肉", "学生证丢了怎么办"):
            self.assertEqual(
                wx.match_wechat_evidence(question, 2, fetcher=_raise_fetcher,
                                         cache_dir=self.cache_dir, now=1),
                [],
            )
        self.assertEqual(wx.match_wechat_evidence("", 2), [])
        self.assertEqual(wx.match_wechat_evidence(None, 2), [])
        self.assertEqual(wx.match_wechat_evidence("军训", 0), [])

    def test_second_call_uses_cache_without_network(self):
        calls = []

        def fetcher(url):
            calls.append(url)
            return _article_html(
                "宿舍用电安全：" + "学生宿舍严禁使用大功率电器，离开时请切断电源。" * 3
            )

        first = wx.match_wechat_evidence(
            "宿舍能用什么电器", 1, fetcher=fetcher,
            cache_dir=self.cache_dir, now=1_000_000,
        )
        self.assertEqual(len(first), 1)
        self.assertEqual(len(calls), 1)
        second = wx.match_wechat_evidence(
            "宿舍能用什么电器", 1, fetcher=_raise_fetcher,
            cache_dir=self.cache_dir, now=1_000_000 + 60,
        )
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]["text"], first[0]["text"])

    def test_catch_all_never_raises(self):
        with patch.object(wx, "match_articles", side_effect=RuntimeError("boom")):
            self.assertEqual(
                wx.match_wechat_evidence("军训", 2, fetcher=_raise_fetcher,
                                         cache_dir=self.cache_dir, now=1),
                [],
            )
        with patch.object(wx, "_article_index", side_effect=RuntimeError("boom")):
            self.assertEqual(wx.match_wechat_evidence("军训", 2), [])

    def test_natural_question_table(self):
        """10 个真实自然问题：每个都能给出能用的 evidence（离线回退 JSONL 文本）。"""
        cases = [
            ("宿舍能用什么电器", "安全小贴士", "大功率电器"),
            ("军训", "军训", "军训"),
            ("奖学金怎么评", "发布会实录", "奖学金"),
            ("转专业要什么条件", "本科招生常见问题答疑", "转专业"),
            ("新生报到要带什么材料", "迎新季", "材料"),
            ("选课怎么选", "2026年秋季学期", "选课"),
            ("食堂在哪里", "2026迎新季", "食堂"),
            ("快递站在哪", "园区新生指南", "快递"),
            ("社团招新", "社团招新", "社团"),
            ("校园卡怎么充值", "入学须知", "校园卡"),
            ("保研需要什么条件", "保研分享会", "保研"),
            ("军训要准备什么", "军训侧记", "军训"),
        ]
        for question, title_part, text_part in cases:
            with self.subTest(question=question):
                evidence = wx.match_wechat_evidence(
                    question, 2, fetcher=_raise_fetcher,
                    cache_dir=self.cache_dir, now=1_000_000,
                )
                self.assertGreaterEqual(len(evidence), 1)
                self.assertIn(title_part, evidence[0]["title"])
                self.assertIn(text_part, evidence[0]["text"])
                for item in evidence:
                    self.assertLessEqual(len(item["text"]), wx.EXCERPT_CHAR_LIMIT)
                    self.assertTrue(item["text"].strip())
                    self.assertNotIn("evidence_id", item)


if __name__ == "__main__":
    unittest.main()
