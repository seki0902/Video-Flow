import io
import json
import os
import unittest
import urllib.error
import tempfile
from pathlib import Path
from unittest.mock import patch

import review_cloud


class CloudTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(review_cloud.conversations,'ROOT',self.root))
        self.env = patch.dict(os.environ, {
            "DEEPSEEK_API_KEY": "test-key",
            "GEMINI_API_KEY": "test-key",
            "FLOW_GEMINI_MODEL": "gemini-test",
        }, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.opener = patch("review_cloud.urllib.request.build_opener")
        self.build = self.opener.start()
        self.addCleanup(self.opener.stop)
        self.open = self.build.return_value.open

    def respond(self, body):
        self.open.return_value = io.BytesIO(json.dumps(body).encode())

    def test_confirmation_precedes_any_request(self):
        with self.assertRaises(PermissionError):
            review_cloud.call("deepseek", "hello", [])
        self.build.assert_not_called()

    def test_deepseek(self):
        self.respond({"choices": [{"message": {"content": '{"ok":true}'}}]})
        self.assertEqual(review_cloud.call("deepseek", "review", [], confirmed=True), {"ok": True})
        req = self.open.call_args.args[0]
        body = json.loads(req.data)
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertEqual(body["response_format"]["type"], "json_object")
        self.assertEqual(req.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(self.open.call_args.kwargs["timeout"], 30)
        self.open.assert_called_once()

    def test_gemini(self):
        self.respond({"candidates": [{"content": {"parts": [{"text": '{"ok":true}'}]}}]})
        frame = bytes.fromhex("ffd8ff0011")
        self.assertEqual(review_cloud.call("gemini", "review", [frame], confirmed=True), {"ok": True})
        req = self.open.call_args.args[0]
        body = json.loads(req.data)
        self.assertTrue(req.full_url.endswith("/gemini-test:generateContent"))
        self.assertEqual(body["contents"][0]["parts"][1]["inlineData"]["mimeType"], "image/jpeg")
        page=(self.root/'对话记录.html').read_text(encoding='utf8')
        self.assertIn('Gemini',page)
        self.assertNotIn('test-key',page)
        self.assertEqual(next(self.root.rglob('*.jpg')).read_bytes(),frame)

    def test_rejections(self):
        frame = bytes.fromhex("ffd8ff")
        for provider, images in [("other", []), ("deepseek", [frame]), ("gemini", [frame] * 7), ("gemini", [b"bad"])]:
            with self.assertRaises(ValueError):
                review_cloud.call(provider, "review", images, confirmed=True)
        with patch.dict(os.environ, {"FLOW_GEMINI_MODEL": "../bad"}):
            with self.assertRaises(ValueError):
                review_cloud.call("gemini", "review", [], confirmed=True)
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": ""}):
            with self.assertRaises(ValueError):
                review_cloud.call("deepseek", "review", [], confirmed=True)
        with patch.object(review_cloud, "_MAX_REQUEST", 2):
            with self.assertRaises(ValueError):
                review_cloud.call("deepseek", "review", [], confirmed=True)
        self.build.assert_not_called()

    def test_errors_are_sanitized_and_not_retried(self):
        self.open.side_effect = urllib.error.HTTPError("secret", 302, "secret", {}, None)
        with self.assertRaisesRegex(RuntimeError, "^Cloud API returned HTTP 302\\.$"):
            review_cloud.call("deepseek", "review", [], confirmed=True)
        self.open.assert_called_once()
        handler = self.build.call_args.args[0]
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://example.com"))

    def test_invalid_output(self):
        self.respond({"choices": [{"message": {"content": "[]"}}]})
        with self.assertRaisesRegex(RuntimeError, "JSON object"):
            review_cloud.call("deepseek", "review", [], confirmed=True)


if __name__ == "__main__":
    unittest.main()
