from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p05_01_workflow import WorkflowEngine
from p05_reply_provider import MockReplyProvider


class ManualAssistedTests(unittest.TestCase):
    def test_manual_message_is_distinct_from_synthetic_and_eligible(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "manual.sqlite3", provider=MockReplyProvider())
            engine.start()
            result = engine.submit_manual("真实聊天消息", "manual-key-1", "p07-account",
                                          "thread-real-1", "external-real-1", "测试参与者",
                                          now=0.0)
            event = engine.events()[0]
            self.assertEqual(event["source"], "manual_assisted")
            self.assertEqual(event["identityConfidence"], "operator_verified")
            self.assertEqual(event["state"], "BUFFERING")
            self.assertNotEqual(event["source"], "synthetic")
            engine.close()

    def test_manual_duplicate_key_does_not_duplicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "manual.sqlite3", provider=MockReplyProvider())
            engine.start()
            engine.submit_manual("第一条", "manual-dup", "p07-account", "thread-dup",
                                 "external-dup", now=0.0)
            second = engine.submit_manual("重复", "manual-dup", "p07-account", "thread-dup",
                                          "external-dup", now=0.0)
            self.assertTrue(second.duplicate)
            self.assertEqual(len(engine.events()), 1)
            engine.close()


if __name__ == "__main__":
    unittest.main()
