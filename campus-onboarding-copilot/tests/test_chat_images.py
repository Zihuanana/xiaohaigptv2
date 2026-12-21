# -*- coding: utf-8 -*-
"""dev23 图片输入离线单测：chat_images.py 的白名单 / 落盘 / 读取 / 防穿越。"""
import base64
import tempfile
import unittest
from pathlib import Path

from campus_copilot import chat_images as ci

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
_PNG_URL = "data:image/png;base64," + base64.b64encode(_PNG).decode()


class ChatImagesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old = ci.IMAGE_DIR
        ci.IMAGE_DIR = Path(self._tmp.name) / "chat_images"

    def tearDown(self):
        ci.IMAGE_DIR = self._old
        self._tmp.cleanup()

    def test_normalize_accepts_only_image_data_urls(self):
        self.assertEqual(ci.normalize_images([_PNG_URL]), [_PNG_URL])
        self.assertEqual(ci.normalize_images(["http://x/a.png", "data:text/html;base64,AAA", "", None]), [])
        self.assertEqual(ci.normalize_images("not-a-list"), [])
        many = ci.normalize_images([_PNG_URL] * 10)
        self.assertEqual(len(many), ci.MAX_IMAGES)

    def test_save_and_read_roundtrip(self):
        saved = ci.save_images([_PNG_URL])
        self.assertEqual(len(saved), 1)
        name = saved[0]["name"]
        self.assertTrue(saved[0]["url"].startswith("/api/chat-images/"))
        p = ci.image_path(name)
        self.assertIsNotNone(p)
        self.assertEqual(p.read_bytes(), _PNG)
        self.assertEqual(ci.content_type(p), "image/png")
        # 同内容去重 / 第二次不报错
        self.assertEqual(ci.save_images([_PNG_URL])[0]["name"], name)

    def test_reject_traversal_and_bad_names(self):
        self.assertIsNone(ci.image_path("../conversations.json"))
        self.assertIsNone(ci.image_path("abc.png"))
        self.assertIsNone(ci.image_path("0" * 24 + ".exe"))
        self.assertEqual(ci.save_images(["data:image/png;base64,%%%"]), [])


if __name__ == "__main__":
    unittest.main()
