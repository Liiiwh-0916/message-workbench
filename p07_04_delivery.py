#!/usr/bin/env python3
"""P07-04 platform-send delivery gate and independent quota.

No platform adapter is implemented. A trusted platform result must be supplied
by a future authorized adapter; this module only makes the decision atomic and
testable.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class DeliverySnapshot:
    account_authorized: bool
    contact_blocked: bool
    control_state: str
    delivery_state: str | None
    generation_attempt: int
    expected_attempt: int
    trusted_result: bool = False
    quota_used: int = 0
    quota_limit: int = 20


@dataclass
class DeliveryDecision:
    action: str
    reason: str
    send_allowed: bool = False
    confirm_allowed: bool = False


class DeliveryGate:
    def preflight(self, snapshot: DeliverySnapshot) -> DeliveryDecision:
        """Check whether a generated reply may be handed to the sender."""
        if not snapshot.account_authorized:
            return DeliveryDecision("REJECT", "ACCOUNT_NOT_AUTHORIZED")
        if snapshot.contact_blocked:
            return DeliveryDecision("SUPPRESS", "CONTACT_BLOCKED")
        if snapshot.control_state != "NORMAL":
            return DeliveryDecision("SUPPRESS", "MANUAL_PAUSE")
        if snapshot.delivery_state != "GENERATED":
            return DeliveryDecision("REJECT", "NOT_GENERATED")
        if snapshot.generation_attempt != snapshot.expected_attempt:
            return DeliveryDecision("REJECT", "STALE_GENERATION")
        if snapshot.quota_used >= snapshot.quota_limit:
            return DeliveryDecision("REJECT", "PLATFORM_SEND_QUOTA")
        return DeliveryDecision("SEND", "SEND_PREFLIGHT_OK", send_allowed=True)

    def check(self, snapshot: DeliverySnapshot) -> DeliveryDecision:
        if not snapshot.account_authorized:
            return DeliveryDecision("REJECT", "ACCOUNT_NOT_AUTHORIZED")
        if snapshot.contact_blocked:
            return DeliveryDecision("SUPPRESS", "CONTACT_BLOCKED")
        if snapshot.control_state != "NORMAL":
            return DeliveryDecision("SUPPRESS", "MANUAL_PAUSE")
        if snapshot.delivery_state in ("CONFIRMED",):
            return DeliveryDecision("NO_OP", "ALREADY_CONFIRMED")
        if snapshot.delivery_state == "UNKNOWN":
            return DeliveryDecision("RECONCILE", "DELIVERY_UNKNOWN")
        if snapshot.delivery_state in ("SUPPRESSED",):
            return DeliveryDecision("REJECT", "SUPPRESSED")
        if snapshot.generation_attempt != snapshot.expected_attempt:
            return DeliveryDecision("REJECT", "STALE_GENERATION")
        if snapshot.quota_used >= snapshot.quota_limit:
            return DeliveryDecision("REJECT", "PLATFORM_SEND_QUOTA")
        if not snapshot.trusted_result:
            return DeliveryDecision("UNKNOWN", "NO_TRUSTED_DELIVERY_RESULT")
        return DeliveryDecision("CONFIRM", "TRUSTED_DELIVERY", send_allowed=True,
                                confirm_allowed=True)


class PlatformSendQuota:
    """Independent platform-send quota; separate from model generation limits."""

    def __init__(self, path: str | Path = "runtime/p07_delivery_quota.sqlite3"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS platform_send_quota ("
                        "account_key TEXT NOT NULL, window_start INTEGER NOT NULL,"
                        "used INTEGER NOT NULL, PRIMARY KEY(account_key, window_start))")
        self.db.commit()

    def used(self, account_key: str, window_seconds: int = 3600,
             now: int | None = None) -> int:
        now = int(time.time()) if now is None else now
        start = now - (now % window_seconds)
        row = self.db.execute("SELECT used FROM platform_send_quota "
                              "WHERE account_key=? AND window_start=?",
                              (account_key, start)).fetchone()
        return int(row[0]) if row else 0

    def record(self, account_key: str, window_seconds: int = 3600,
               now: int | None = None) -> int:
        now = int(time.time()) if now is None else now
        start = now - (now % window_seconds)
        self.db.execute("INSERT INTO platform_send_quota(account_key,window_start,used) "
                        "VALUES(?,?,1) ON CONFLICT(account_key,window_start) "
                        "DO UPDATE SET used=used+1", (account_key, start))
        self.db.commit()
        return self.used(account_key, window_seconds, now)

    def close(self) -> None:
        self.db.close()
