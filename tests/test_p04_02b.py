"""P04-02B RiskGuard tests; no Facebook and no API calls."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import p03_02b_standardize as p  # noqa: E402
from p04_02b_risk_guard import RiskGuard, RiskSnapshot  # noqa: E402


def inbound() -> p.MessageEvent:
    return p.EventRegistry().normalize(p.RawMessage(
        source="synthetic", account_key="a", conversation_key="c",
        content="hello", direction="inbound", external_user_key="u",
        test_message_key="risk-k1",
    ))


class RiskGuardTests(unittest.TestCase):
    def test_allowed_when_all_guards_pass(self) -> None:
        d = RiskGuard().check(inbound(), RiskSnapshot(platform_window_known=True))
        self.assertTrue(d.allowed)
        self.assertEqual(d.reason, "ALLOWED")

    def test_outbound_is_rejected(self) -> None:
        event = p.EventRegistry().normalize(p.RawMessage(
            source="bitbrowser_dom", account_key="a", conversation_key="c",
            content="TEST-006", direction="outbound",
        ))
        d = RiskGuard().check(event, RiskSnapshot(platform_window_known=True))
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "OUTBOUND_OR_UNKNOWN_DIRECTION")

    def test_stop_contact_has_priority(self) -> None:
        d = RiskGuard().check(inbound(), RiskSnapshot(contact_blocked=True, platform_window_known=True))
        self.assertFalse(d.allowed)
        self.assertTrue(d.requires_manual)

    def test_manual_pause_and_circuit_block(self) -> None:
        self.assertEqual(
            RiskGuard().check(inbound(), RiskSnapshot(control_state="PAUSED", platform_window_known=True)).reason,
            "MANUAL_PAUSE",
        )
        self.assertEqual(
            RiskGuard().check(inbound(), RiskSnapshot(circuit_open=True, platform_window_known=True)).reason,
            "CIRCUIT_OPEN",
        )
        self.assertEqual(
            RiskGuard().check(inbound(), RiskSnapshot(platform_error=True, platform_window_known=True)).reason,
            "PLATFORM_ERROR",
        )

    def test_rate_limit(self) -> None:
        d = RiskGuard().check(
            inbound(),
            RiskSnapshot(outbound_replies_last_hour=30, max_replies_per_hour=30, platform_window_known=True),
        )
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "RATE_LIMITED")

    def test_unknown_official_window_blocks_auto(self) -> None:
        d = RiskGuard().check(inbound(), RiskSnapshot(platform_window_known=False))
        self.assertFalse(d.allowed)
        self.assertEqual(d.reason, "PLATFORM_WINDOW_UNKNOWN")
        self.assertTrue(d.requires_manual)


if __name__ == "__main__":
    unittest.main()
