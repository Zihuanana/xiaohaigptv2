"""v2（2026-12-17）浏览器插件：page_context 规范化 + DDL 条目规整 的离线单测。"""
import unittest

from campus_copilot.page_context import (
    PAGE_HTML_MAX,
    PAGE_TEXT_MAX,
    normalize_page_context,
)
from campus_copilot.page_tools import normalize_items


class PageContextTest(unittest.TestCase):
    def test_none_for_junk(self):
        self.assertIsNone(normalize_page_context(None))
        self.assertIsNone(normalize_page_context("x"))
        self.assertIsNone(normalize_page_context({}))
        self.assertIsNone(normalize_page_context({"url": "", "title": "", "text": ""}))

    def test_truncates_text(self):
        ctx = normalize_page_context({"url": "https://a.example/x", "title": "T", "text": "a" * 999999})
        self.assertEqual(len(ctx["text"]), PAGE_TEXT_MAX)
        self.assertEqual(ctx["url"], "https://a.example/x")
        self.assertFalse(ctx["is_login"])

    def test_login_flag_aliases(self):
        self.assertTrue(normalize_page_context({"url": "https://x", "is_login": True})["is_login"])
        self.assertTrue(normalize_page_context({"url": "https://x", "login_page": 1})["is_login"])

    def test_selection_only_is_valid(self):
        ctx = normalize_page_context({"selection": "选中的文字"})
        self.assertEqual(ctx["selection"], "选中的文字")

    def test_html_and_elements_pass_through(self):
        ctx = normalize_page_context({
            "url": "https://x", "title": "T", "text": "t",
            "html": "<main><a href='/x'>进入课程</a></main>",
            "elements": [{"tag": "a", "text": "进入课程", "href": "/x"},
                         {"tag": "input", "type": "text", "placeholder": "学号", "name": "sid"},
                         {"tag": "div"}],
        })
        self.assertIn("<main>", ctx["html"])
        self.assertEqual(len(ctx["elements"]), 2)
        self.assertEqual(ctx["elements"][0]["href"], "/x")

    def test_html_is_truncated(self):
        ctx = normalize_page_context({"url": "https://x", "html": "<p>" + "a" * 999999 + "</p>"})
        self.assertEqual(len(ctx["html"]), PAGE_HTML_MAX)

    def test_login_page_never_carries_html_or_elements(self):
        ctx = normalize_page_context({"url": "https://x", "is_login": True,
                                      "html": "<input>", "elements": [{"tag": "input", "name": "pw"}],
                                      "text": "秘密", "selection": "秘密"})
        self.assertTrue(ctx["is_login"])
        self.assertNotIn("html", ctx)
        self.assertNotIn("elements", ctx)

    def test_extract_uses_bigger_caps(self):
        """dev4：/api/extract/deadlines 用更大上限（长待办页不被 6000 字截断）。"""
        ctx = normalize_page_context(
            {"url": "https://x", "text": "a" * 30000, "html": "<p>" + "b" * 40000 + "</p>",
             "elements": [{"tag": "a", "text": str(i)} for i in range(900)]},
            text_max=24000, html_max=36000, elements_max=800,
        )
        self.assertEqual(len(ctx["text"]), 24000)
        self.assertEqual(len(ctx["html"]), 36000)
        self.assertEqual(len(ctx["elements"]), 800)


class NormalizeItemsTest(unittest.TestCase):
    def test_keeps_more_than_60_items(self):
        raw = [{"title": "作业%d" % i, "due": "2027-01-%02d" % (1 + i % 28)} for i in range(130)]
        out = normalize_items(raw)
        self.assertEqual(len(out), 120)

    def test_filters_and_sorts(self):
        raw = [
            {"title": "期末考", "kind": "exam", "due": "2027-01-05 09:00", "course": "高数"},
            {"title": "", "due": "2027-01-01"},
            {"title": "作业1", "kind": "ddl", "due": "2026-12-20 23:59"},
            {"title": "作业1", "kind": "ddl", "due": "2026-12-20 23:59"},  # 重复
            {"title": "无日期", "kind": "ddl", "due": None},
        ]
        out = normalize_items(raw, kind_hint="auto")
        self.assertEqual([x["title"] for x in out], ["作业1", "期末考", "无日期"])
        self.assertEqual(out[1]["kind"], "exam")

    def test_bad_due_kept_as_text(self):
        out = normalize_items([{"title": "测验", "due": "下周三晚上", "kind": "ddl"}])
        self.assertEqual(out[0]["due"], "")
        self.assertIn("下周三晚上", out[0]["due_text"])

    def test_kind_hint(self):
        out = normalize_items([{"title": "x", "due": "2027-01-01"}], kind_hint="exam")
        self.assertEqual(out[0]["kind"], "exam")

    def test_non_list(self):
        self.assertEqual(normalize_items(None), [])
        self.assertEqual(normalize_items({"a": 1}), [])


if __name__ == "__main__":
    unittest.main()
