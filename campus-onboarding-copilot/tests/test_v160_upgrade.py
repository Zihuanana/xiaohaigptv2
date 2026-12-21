"""v1.5.1 / 2026-12「DeepSeek 全家桶」升级的离线单测。

只测纯函数（不发网络请求）：latest_reminder 格式、annotation→[Wn] 插入、
sources 摊平、置信度归一化、地图接口默认值、站点分级。
"""
import unittest

from campus_copilot.chat import (
    _site_tier,
    normalize_confidence,
    normalize_uncertain,
    suggestions_from_context,
)
from campus_copilot.campus_map import campus_map_payload
from campus_copilot.composition import latest_reminder_text
from campus_copilot.deepseek_web import _annotate, _collect_sources


class LatestReminderTest(unittest.TestCase):
    def test_format_has_five_parts(self):
        text = latest_reminder_text("海南陵水")
        parts = text.split(",")
        self.assertEqual(len(parts), 5, text)
        self.assertRegex(parts[0], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn(parts[1], ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"))
        self.assertEqual(parts[2], "海南陵水")
        self.assertEqual(parts[3], "Web")
        self.assertEqual(parts[4], "中文")


class AnnotationTest(unittest.TestCase):
    def test_inserts_markers_at_end_index(self):
        text = "你好世界。这是第二句。"
        anns = [
            {"type": "url_citation", "url_citation": {"url": "https://a.com", "title": "A", "start_index": 0, "end_index": 4}},
            {"type": "url_citation", "url_citation": {"url": "https://b.com", "title": "B", "start_index": 5, "end_index": 10}},
        ]
        out, cited, ordered = _annotate(text, anns, {"https://a.com": 1, "https://b.com": 2})
        self.assertEqual(out, "你好世界 [W1]。这是第二句 [W2]。")
        self.assertEqual(cited, ["W1", "W2"])
        self.assertEqual(ordered, ["https://a.com", "https://b.com"])

    def test_ignores_unknown_urls_and_bad_index(self):
        text = "abcdef"
        anns = [{"type": "url_citation", "url_citation": {"url": "https://x.com", "end_index": 3}},
                {"type": "url_citation", "url_citation": {"url": "https://a.com", "end_index": "boom"}}]
        out, cited, _ = _annotate(text, anns, {"https://a.com": 1})
        self.assertEqual(out, "abcdef")
        self.assertEqual(cited, [])

    def test_same_position_does_not_duplicate_marker(self):
        text = "abcdef"
        anns = [
            {"type": "url_citation", "url_citation": {"url": "https://a.com", "end_index": 3}},
            {"type": "url_citation", "url_citation": {"url": "https://b.com", "end_index": 3}},
        ]
        out, _, _ = _annotate(text, anns, {"https://a.com": 1, "https://b.com": 2})
        self.assertEqual(out, "abc [W2]def")


class CollectSourcesTest(unittest.TestCase):
    def test_flattens_and_dedupes_sources_and_pages(self):
        calls = [
            {"calls": [
                {"type": "deepseek_web_search", "sources": [
                    {"url": "https://a.com", "title": "A", "snippet": "sa"},
                    {"url": "https://b.com", "title": "B", "snippet": "sb"},
                ]},
                {"type": "deepseek_read_url", "page": {"url": "https://a.com", "title": "A2"}},
                {"type": "deepseek_read_url", "page": {"url": "https://c.com", "title": "C"}},
            ]}
        ]
        out = _collect_sources(calls)
        self.assertEqual([s["url"] for s in out], ["https://a.com", "https://b.com", "https://c.com"])
        self.assertEqual(out[0]["title"], "A")

    def test_not_a_list(self):
        self.assertEqual(_collect_sources(None), [])


class ConfidenceTest(unittest.TestCase):
    def test_normalize_confidence(self):
        self.assertEqual(normalize_confidence(" HIGH "), "high")
        self.assertEqual(normalize_confidence("low"), "low")
        self.assertIsNone(normalize_confidence("maybe"))
        self.assertIsNone(normalize_confidence(None))

    def test_normalize_uncertain(self):
        self.assertEqual(normalize_uncertain("a"), ["a"])
        self.assertEqual(normalize_uncertain(["a", " ", "b"]), ["a", "b"])
        self.assertEqual(normalize_uncertain(None), [])
        self.assertEqual(len(normalize_uncertain(["x"] * 20)), 6)

    def test_site_tier(self):
        self.assertEqual(_site_tier("https://hainan.cuc.edu.cn/x"), "official")
        self.assertEqual(_site_tier("https://mp.weixin.qq.com/s/abc"), "wechat")
        self.assertEqual(_site_tier("https://example.com/a"), "web")
        self.assertEqual(_site_tier("not a url"), "web")

    def test_suggestions_dedupe(self):
        ctx = {"evidence": [
            {"title": "入学指南", "source_url": "files/入学指南.pdf"},
            {"title": "入学指南", "source_url": "files/入学指南.pdf"},
            {"title": "校历", "source_url": "/files/校历.html"},
        ]}
        out = suggestions_from_context(ctx)
        self.assertEqual([x["title"] for x in out], ["入学指南", "校历"])


class CampusMapTest(unittest.TestCase):
    def test_default_payload_is_placeholder_with_lines(self):
        p = campus_map_payload()
        self.assertFalse(p["enabled"])
        self.assertEqual(p["provider"], "central-go-openmap")
        self.assertIn("title", p)
        self.assertTrue(p["lines"])
        self.assertIn("stations", p["lines"][0])
        self.assertIn("station_count", p["lines"][0])


if __name__ == "__main__":
    unittest.main()
