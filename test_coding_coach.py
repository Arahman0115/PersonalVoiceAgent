import unittest
from contextlib import ExitStack
from unittest.mock import patch

import server
from spoken_reply import SpokenReply


class SpokenReplyTest(unittest.TestCase):
    def test_streamed_markdown_code_and_complexity(self):
        speech = SpokenReply()
        out = []
        for token in ("### First hint\n1. ", "Keep a **map**. ", "``", "`python\n",
                      "assert False\n", "`", "``\n", "Use `nums[0]` and O(n log n)."):
            out.extend(speech.add(token))
        out.extend(speech.add(final=True))
        self.assertEqual(out, ["Keep a map.", "Use nums at index 0 and big O of en log en."])

    def test_code_only_reply_refers_to_chat(self):
        self.assertEqual(SpokenReply().add("~~~python\nprint('hello')\n~~~", final=True),
                         ["The code is in the chat."])


class CodingCoachTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.conversation = "835ff524-4f57-49d0-b4b5-e9695783679b"
        self.start = stack.enter_context(patch.object(server.CHAT_HISTORY, "start_turn"))
        self.models = stack.enter_context(patch.object(server, "ollama_model_names", return_value={
            server.CODER_MODEL, server.VISION_MODELS[0],
        }))
        stack.enter_context(patch.object(server.PERSONAL, "context", return_value=[]))
        stack.enter_context(patch.object(server.THREADLINE, "context_for", return_value=None))

    def request(self, text, *, earlier=None, **data):
        messages = [{"role": "user", "content": value} for value in (earlier, text) if value]
        self.start.return_value = (1, messages)
        return server.chat_payload({"model": server.MODELS[0], "conversation": self.conversation,
                                    "text": text, **data}, auto_coder=True)[1]

    def test_hint_keeps_coaching_context_without_switching_models(self):
        payload = self.request("What should I try next?", earlier="Help me with this LeetCode problem.")
        self.assertEqual(payload["model"], server.MODELS[0])
        self.assertIn("one actionable hint", payload["messages"][0]["content"])
        self.models.assert_not_called()

    def test_text_only_implementation_uses_coder_when_present(self):
        payload = self.request("Show me the code.", earlier="Help me with this LeetCode problem.")
        self.assertEqual(payload["model"], server.CODER_MODEL)
        self.models.return_value = set()
        self.assertEqual(self.request("Show me the code.", earlier="LeetCode hints")["model"], server.MODELS[0])

    def test_screenshot_keeps_vision_model(self):
        with patch.object(server.SCREEN_CAPTURE, "image", return_value=b"screen"):
            payload = self.request("Show me the full solution for this LeetCode problem.", screen=self.conversation)
        self.assertEqual(payload["model"], server.VISION_MODELS[0])
        self.assertTrue(payload["messages"][-1]["images"])
