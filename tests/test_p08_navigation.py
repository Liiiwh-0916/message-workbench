from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03_03a_dynamic import conversation_key as conversation_hash
from p07_05_browser_sender import BrowserSender


class FakeCdp:
    def __init__(self, observer):
        self.observer = observer

    def call(self, method, params=None, session_id=None):
        if method == "Page.navigate":
            self.observer.url = params["url"]
            return {"result": {}}
        return {"result": {}}


class FakeObserver:
    def __init__(self):
        self.url = "https://www.facebook.com/messages/e2ee/t/old"
        self._status = {"connected": True, "threadId": "old",
                        "conversationKey": "dom:old", "pausedReason": None}
        self.lock = threading.RLock()
        self._session = "session"
        self._cdp = FakeCdp(self)

    def _evaluate(self, expression):
        if "location.href" in expression:
            return self.url
        if "contenteditable" in expression and "querySelector" in expression:
            return True
        return ""


class NavigationTests(unittest.TestCase):
    def test_navigates_to_target_thread_before_send(self):
        observer = FakeObserver()
        sender = BrowserSender(observer)
        self.assertTrue(sender._navigate_to_thread("target-123"))
        self.assertIn("/messages/e2ee/t/target-123", observer.url)
        self.assertEqual(observer._status["threadId"], "target-123")
        self.assertEqual(observer._status["pausedReason"], "TARGET_NAVIGATED")


if __name__ == "__main__":
    unittest.main()


class DryRunObserver(FakeObserver):
    def __init__(self):
        super().__init__()
        self.url = "https://www.facebook.com/messages/e2ee/t/target-123"
        self.composer = ""
        self._status.update({"threadId": "target-123",
                             "conversationKey": conversation_hash(self.url.split("?")[0])})

    def _evaluate(self, expression):
        if "location.href" in expression:
            return self.url
        if "innerText" in expression:
            return self.composer
        if "contenteditable" in expression and "querySelector" in expression:
            return True
        return ""


class DryRunCdp(FakeCdp):
    def call(self, method, params=None, session_id=None):
        if method == "Input.insertText":
            self.observer.composer = params["text"]
        return {"result": {}}


class BrowserSenderDryRunTests(unittest.TestCase):
    def test_send_does_not_shadow_conversation_hash(self):
        observer = DryRunObserver()
        observer._cdp = DryRunCdp(observer)
        result = BrowserSender(observer).send(
            observer._status["conversationKey"], "hello", dry_run=True, target_thread_id="target-123"
        )
        self.assertEqual(result["status"], "DRY_RUN")
        self.assertNotEqual(result.get("reason"), "SEND_EXCEPTION")
