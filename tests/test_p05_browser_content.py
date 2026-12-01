from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p05_03_browser import extract_content


class BrowserContentTests(unittest.TestCase):
    def test_prefers_aria_message_over_sender_name(self):
        self.assertEqual(
            extract_content("Mohamed\nhelo\nEnter，消息由Mohamed发送于16:58：helo",
                            "16:58，Mohamed：helo"),
            "helo",
        )

    def test_synthetic_marker_still_works(self):
        self.assertEqual(
            extract_content("Andre Lwh\n你发送了\nTEST-016",
                            "Enter，消息由你发送于15:30：TEST-016"),
            "TEST-016",
        )


if __name__ == "__main__":
    unittest.main()
