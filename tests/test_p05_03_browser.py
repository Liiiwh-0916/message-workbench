"""P05-03 read-only browser observer unit tests; no BitBrowser connection."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
from p05_01_workflow import WorkflowEngine, WorkflowState  # noqa: E402
from p05_03_browser import BrowserObserver  # noqa: E402


class BrowserObserverTests(unittest.TestCase):
    def test_safety_check_blocks_login_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            observer = BrowserObserver(WorkflowEngine(Path(tmp) / "w.sqlite3"))
            self.assertEqual(
                observer._safety_check({"url": "https://www.facebook.com/checkpoint/123"}),
                "SECURITY_OR_LOGIN_REQUIRED",
            )
            self.assertEqual(
                observer._safety_check({"url": "https://www.facebook.com/messages", "text": "安全验证"}),
                "SECURITY_OR_LOGIN_REQUIRED",
            )
            self.assertIsNone(observer._safety_check({"url": "https://www.facebook.com/messages/e2ee/t/x", "text": "hello"}))
            observer.engine.close()

    def test_path_template_hides_thread_id(self) -> None:
        self.assertEqual(
            BrowserObserver._page_path_template("https://www.facebook.com/messages/e2ee/t/12345"),
            "/messages/e2ee/t/{thread_id}",
        )

    def test_same_text_distinct_data_message_ids_are_independent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "w.sqlite3")
            first = engine.observe(p.RawMessage(
                source="bitbrowser_dom", account_key="a", conversation_key="dom:c",
                content="TEST-016", direction="outbound", source_message_id="mid-1",
                page_title="Messenger",
            ))
            second = engine.observe(p.RawMessage(
                source="bitbrowser_dom", account_key="a", conversation_key="dom:c",
                content="TEST-016", direction="outbound", source_message_id="mid-2",
                page_title="Messenger",
            ))
            again = engine.observe(p.RawMessage(
                source="bitbrowser_dom", account_key="a", conversation_key="dom:c",
                content="TEST-016", direction="outbound", source_message_id="mid-1",
                page_title="Messenger",
            ))
            self.assertNotEqual(first.event_id, second.event_id)
            self.assertFalse(first.duplicate)
            self.assertFalse(second.duplicate)
            self.assertTrue(again.duplicate)
            self.assertEqual(len(engine.events()), 2)
            self.assertEqual({e["direction"] for e in engine.events()}, {"outbound"})
            engine.close()

    def test_observer_script_reads_nested_aria_and_marks_settle_uncertain(self) -> None:
        from p05_03_browser import INSTALL_SCRIPT
        self.assertIn("data-message-id", INSTALL_SCRIPT)
        self.assertIn("uncertainBaseline", INSTALL_SCRIPT)
        self.assertIn("你[：:]", INSTALL_SCRIPT)

    def test_real_observation_is_read_only_and_never_buffered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "w.sqlite3")
            observer = BrowserObserver(engine)
            raw = p.RawMessage(
                source="bitbrowser_dom", account_key="a", conversation_key="dom:c",
                content="TEST-006", direction="outbound", page_title="Messenger",
            )
            result = engine.observe(raw)
            self.assertEqual(result.state, WorkflowState.OBSERVED)
            self.assertFalse(result.buffered)
            self.assertEqual(engine.tick(100.0), [])
            self.assertEqual(engine.replies(), [])
            self.assertEqual(observer.status()["dataSource"], "OBSERVED")
            observer.engine.close()


if __name__ == "__main__":
    unittest.main()
