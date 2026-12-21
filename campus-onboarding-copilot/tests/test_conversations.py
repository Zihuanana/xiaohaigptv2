# -*- coding: utf-8 -*-
"""对话管理（2026-12-18 dev20）离线单测：conversations.py 的存取 / 列表 / 标题 / favicon / 删除 / 历史恢复。"""
import tempfile
import unittest
from pathlib import Path

from campus_copilot import conversations as conv


def _result(sid, query, answer, title="", **kw):
    d = {"session_id": sid, "query": query, "answer": answer, "title": title,
         "answer_status": "answered", "confidence": "high", "source": "corpus",
         "citations": ["S1"], "citation_metadata": {"S1": {"title": "t"}}}
    d.update(kw)
    return d


class ConversationStoreTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = conv.CONV_PATH
        conv.CONV_PATH = Path(self._tmp.name) / "conversations.json"

    def tearDown(self):
        conv.CONV_PATH = self._old
        self._tmp.cleanup()

    def test_record_title_page_and_list(self):
        page = {"url": "https://courses.cuc.edu.cn/course/1", "title": "畅课", "favicon": "https://courses.cuc.edu.cn/favicon.ico"}
        s = conv.record_turn(_result("s1", "海韵广场怎么去中传？", "你好", title="海韵广场到中传"), page)
        self.assertEqual(s["id"], "s1")
        self.assertEqual(s["title"], "海韵广场到中传")
        self.assertEqual(s["turns"], 1)
        self.assertEqual(s["page"]["favicon"], "https://courses.cuc.edu.cn/favicon.ico")
        items = conv.list_conversations()
        self.assertEqual([i["id"] for i in items], ["s1"])
        self.assertNotIn("messages", items[0])

    def test_title_fallen_back_to_query_and_page_favicon_derived(self):
        conv.record_turn(_result("s2", "军训要准备什么？", "x"), {"url": "https://a.example/x", "title": "A"})
        c = conv.get_conversation("s2")
        self.assertEqual(c["title"], "军训要准备什么？")
        self.assertEqual(c["page"]["favicon"], "https://a.example/favicon.ico")

    def test_get_history_and_delete(self):
        conv.record_turn(_result("s3", "q1", "a1"), None)
        conv.record_turn(_result("s3", "q2", "a2"), None)
        c = conv.get_conversation("s3")
        self.assertEqual(c["turns"], 2)
        self.assertEqual(len(c["messages"]), 4)
        h = conv.history_for_session("s3")
        self.assertEqual(h[0], {"role": "user", "content": "q1"})
        self.assertEqual(h[-1], {"role": "assistant", "content": "a2"})
        self.assertTrue(conv.delete_conversation("s3"))
        self.assertIsNone(conv.get_conversation("s3"))
        self.assertEqual(conv.history_for_session("s3"), [])
        self.assertFalse(conv.delete_conversation("s3"))

    def test_list_sorted_by_updated(self):
        conv.record_turn(_result("a", "qa", "aa", title="A"), None)
        conv.record_turn(_result("b", "qb", "ab", title="B"), None)
        ids = [i["id"] for i in conv.list_conversations()]
        self.assertEqual(ids, ["b", "a"])
        conv.record_turn(_result("a", "qa2", "aa2"), None)  # 更新 a → 应该排到最前
        self.assertEqual([i["id"] for i in conv.list_conversations()], ["a", "b"])
        self.assertEqual(conv.list_conversations()[0]["title"], "A")  # 新回合没带标题 → 保留旧标题

    def test_record_ignores_junk(self):
        self.assertIsNone(conv.record_turn(None))
        self.assertIsNone(conv.record_turn({"session_id": "x"}))
        self.assertEqual(conv.list_conversations(), [])

    def test_page_context_snapshot_for_sidebar_followup(self):
        # dev23：侧边栏对话的来源页面文本快照，供网页端继续聊时带回 page_context
        page = {
            "url": "https://courses.cuc.edu.cn/course/1", "title": "畅课",
            "text": "这页讲数组和链表", "selection": "链表",
            "screenshot": "data:image/png;base64,AAAA", "html": "<div>big</div>",
            "elements": [{"tag": "a", "text": "进入"}],
        }
        conv.record_turn(_result("s4", "这页讲什么", "讲数组和链表"), page)
        c = conv.get_conversation("s4")
        self.assertEqual(c["page_context"]["text"], "这页讲数组和链表")
        self.assertEqual(c["page_context"]["selection"], "链表")
        for heavy in ("screenshot", "html", "elements"):
            self.assertNotIn(heavy, c["page_context"])
        # 登录页不保存文本
        conv.record_turn(_result("s5", "q", "a"), {"url": "https://x/login", "title": "登录", "is_login": True, "text": "密码"})
        self.assertIsNone(conv.get_conversation("s5").get("page_context"))

    def test_user_images_saved_in_message_and_summary(self):
        # dev23：用户随消息上传的图片（URL 列表）写入 user message 与列表摘要 image_count
        r = _result("s6", "这图里是什么", "是测试图", user_images=["/api/chat-images/abc.png"])
        s = conv.record_turn(r, None)
        self.assertEqual(s["image_count"], 1)
        c = conv.get_conversation("s6")
        self.assertEqual(c["messages"][0]["images"], ["/api/chat-images/abc.png"])
        self.assertEqual(conv.list_conversations()[0]["image_count"], 1)


if __name__ == "__main__":
    unittest.main()
