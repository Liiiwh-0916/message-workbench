#!/usr/bin/env python3
"""P04-02B deterministic Connector-side preflight gate.

This is complementary to the Java ReplyGuard/CircuitBreaker/ReplyLimiter:
it decides whether a normalized event may even be submitted to the AI API.
It never bypasses platform controls and never sends to Facebook.
"""

from __future__ import annotations

from dataclasses import dataclass

import p03_02b_standardize as p


@dataclass
class RiskSnapshot:
    account_allowed: bool = True
    control_state: str = "NORMAL"          # NORMAL / PAUSED / ARCHIVED
    contact_blocked: bool = False
    circuit_open: bool = False
    platform_error: bool = False
    outbound_replies_last_hour: int = 0
    max_replies_per_hour: int = 30
    platform_window_known: bool = False


@dataclass
class RiskDecision:
    allowed: bool
    reason: str
    requires_manual: bool = False


class RiskGuard:
    def check(self, event: p.MessageEvent, snapshot: RiskSnapshot) -> RiskDecision:
        if not snapshot.account_allowed:
            return RiskDecision(False, "ACCOUNT_NOT_AUTHORIZED", True)
        if event.direction != "inbound":
            return RiskDecision(False, "OUTBOUND_OR_UNKNOWN_DIRECTION")
        if snapshot.contact_blocked:
            return RiskDecision(False, "CONTACT_BLOCKED", True)
        if snapshot.control_state != "NORMAL":
            return RiskDecision(False, "MANUAL_PAUSE", True)
        if snapshot.circuit_open:
            return RiskDecision(False, "CIRCUIT_OPEN", True)
        if snapshot.platform_error:
            return RiskDecision(False, "PLATFORM_ERROR", True)
        if snapshot.outbound_replies_last_hour >= snapshot.max_replies_per_hour:
            return RiskDecision(False, "RATE_LIMITED")
        if not snapshot.platform_window_known:
            # Production AUTO must not guess the official messaging window.
            return RiskDecision(False, "PLATFORM_WINDOW_UNKNOWN", True)
        return RiskDecision(True, "ALLOWED")
