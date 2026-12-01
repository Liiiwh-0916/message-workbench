"""P05-03F local browser fixture for the baseline settle window."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p03_03a_dynamic import Cdp  # noqa: E402
from p05_03_browser import INSTALL_SCRIPT  # noqa: E402

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "observer_settle.html"


@unittest.skipUnless(Path(CHROME).exists() and FIXTURE.exists(), "Chrome/fixture unavailable")
class BaselineSettleFixtureTest(unittest.TestCase):
    def test_settle_window_marks_uncertain_and_after_settle_is_new(self) -> None:
        port = 9333
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            process = subprocess.Popen(
                [CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                 "--no-default-browser-check", "--remote-allow-origins=*", f"--user-data-dir={profile}",
                 f"--remote-debugging-port={port}", FIXTURE.as_uri()],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            cdp = None
            sid = None
            try:
                target = None
                for _ in range(40):
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1) as response:
                            version = json.load(response)
                        browser_ws = version["webSocketDebuggerUrl"]
                        cdp = Cdp(browser_ws)
                        targets = cdp.call("Target.getTargets")["result"]["targetInfos"]
                        candidates = [p for p in targets if p.get("type") == "page" and p.get("url", "").startswith("file:")]
                        if candidates:
                            target = candidates[0]
                            break
                    except Exception:
                        if cdp:
                            cdp.close()
                            cdp = None
                    time.sleep(0.25)
                self.assertIsNotNone(target, "fixture page did not start")
                sid = cdp.call("Target.attachToTarget", {"targetId": target["targetId"], "flatten": True})["result"]["sessionId"]
                cdp.call("Runtime.enable", session_id=sid)
                installed = cdp.call("Runtime.evaluate", {"expression": INSTALL_SCRIPT, "returnByValue": True}, session_id=sid)
                value = installed.get("result", {}).get("result", {}).get("value") or {}
                self.assertTrue(value.get("installed"))
                self.assertEqual(value.get("baseline"), 1)

                time.sleep(1.6)
                early = cdp.call("Runtime.evaluate", {
                    "expression": "window.__p05c ? window.__p05c.drain() : []",
                    "returnByValue": True,
                }, session_id=sid).get("result", {}).get("result", {}).get("value") or []
                self.assertEqual(len(early), 1)
                self.assertTrue(early[0].get("uncertainBaseline"))
                self.assertEqual(early[0].get("direction"), "outbound")

                time.sleep(5.5)
                late = cdp.call("Runtime.evaluate", {
                    "expression": "window.__p05c ? window.__p05c.drain() : []",
                    "returnByValue": True,
                }, session_id=sid).get("result", {}).get("result", {}).get("value") or []
                self.assertEqual(len(late), 1)
                self.assertEqual(late[0].get("text"), "TEST-017")
                self.assertFalse(late[0].get("uncertainBaseline"))
            finally:
                if cdp:
                    cdp.close()
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


if __name__ == "__main__":
    unittest.main()
