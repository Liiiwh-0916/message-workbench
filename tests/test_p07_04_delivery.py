from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from p07_04_delivery import DeliveryGate, DeliverySnapshot, PlatformSendQuota


class DeliveryGateTests(unittest.TestCase):
    def snap(self, **kw):
        base = dict(account_authorized=True, contact_blocked=False, control_state="NORMAL",
                    delivery_state="GENERATED", generation_attempt=1, expected_attempt=1,
                    trusted_result=False, quota_used=0, quota_limit=20)
        base.update(kw)
        return DeliverySnapshot(**base)

    def test_send_preflight_reuses_gate(self):
        gate = DeliveryGate()
        ok = gate.preflight(self.snap(delivery_state="GENERATED", quota_used=0))
        self.assertTrue(ok.send_allowed)
        blocked = gate.preflight(self.snap(delivery_state="GENERATED", contact_blocked=True))
        self.assertEqual(blocked.action, "SUPPRESS")
        quota = gate.preflight(self.snap(delivery_state="GENERATED", quota_used=20))
        self.assertEqual(quota.reason, "PLATFORM_SEND_QUOTA")

    def test_trusted_result_confirms(self):
        d = DeliveryGate().check(self.snap(trusted_result=True))
        self.assertEqual(d.action, "CONFIRM")
        self.assertTrue(d.confirm_allowed)

    def test_no_trusted_result_is_unknown_not_send(self):
        d = DeliveryGate().check(self.snap(trusted_result=False))
        self.assertEqual(d.action, "UNKNOWN")
        self.assertFalse(d.send_allowed)

    def test_stop_pause_and_stale_block(self):
        self.assertEqual(DeliveryGate().check(self.snap(contact_blocked=True)).action, "SUPPRESS")
        self.assertEqual(DeliveryGate().check(self.snap(control_state="PAUSED")).action, "SUPPRESS")
        self.assertEqual(DeliveryGate().check(self.snap(generation_attempt=2)).action, "REJECT")

    def test_quota_and_idempotent_confirm(self):
        self.assertEqual(DeliveryGate().check(self.snap(quota_used=20)).reason, "PLATFORM_SEND_QUOTA")
        self.assertEqual(DeliveryGate().check(self.snap(delivery_state="CONFIRMED")).action, "NO_OP")

    def test_quota_is_persistent_and_independent(self):
        with tempfile.TemporaryDirectory() as tmp:
            q = PlatformSendQuota(Path(tmp) / "quota.sqlite3")
            self.assertEqual(q.used("acct"), 0)
            self.assertEqual(q.record("acct"), 1)
            self.assertEqual(q.record("acct"), 2)
            self.assertEqual(q.used("other"), 0)
            q.close()
            q2 = PlatformSendQuota(Path(tmp) / "quota.sqlite3")
            self.assertEqual(q2.used("acct"), 2)
            q2.close()
