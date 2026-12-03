#!/usr/bin/env python3
"""P05-01 standalone WorkflowEngine.

RawMessage -> MessageEvent -> identity/dedupe -> debounce -> RiskGuard ->
ReplyProvider -> persisted processing/reply state.

No backend-java source or database access. No platform send.
"""

from __future__ import annotations

import json
import sqlite3
import concurrent.futures
import random
import threading
import time
import uuid
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

import p03_02b_standardize as p
from p03_03a_store import EventStore
from p04_02a_governance import Batch, ConversationGovernor, DebounceConfig, GovernanceStore
from p04_02b_risk_guard import RiskDecision, RiskGuard, RiskSnapshot
from p05_reply_provider import HttpReplyProvider, MockReplyProvider, ProviderReply, ReplyProvider, ReplyStatus, result_state
from p07_02_integration import IntegrationReplyProvider
from p07_04_delivery import DeliveryGate, DeliverySnapshot, PlatformSendQuota


class WorkflowState:
    OBSERVED = "OBSERVED"
    BUFFERING = "BUFFERING"
    PROCESSING = "PROCESSING"
    GENERATED = "GENERATED"
    SUPPRESSED = "SUPPRESSED"
    STALE = "STALE"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"
    HANDOFF = "HANDOFF"


@dataclass
class WorkflowConfig:
    account_key: str = "p05_local_account"
    conversation_key: str = "p05_local_conversation"
    internal_user_id: str = "p05-local-user"
    internal_conversation_id: str = "p05-local-conversation"
    debounce: DebounceConfig = field(default_factory=DebounceConfig)
    max_events_returned: int = 200


class WorkflowStore:
    """Processing state tables in the same SQLite database as EventStore."""

    def __init__(self, store: EventStore):
        self.db = store.db
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS workflow_event (
              event_id TEXT PRIMARY KEY,
              account_key TEXT NOT NULL,
              conversation_key TEXT NOT NULL,
              state TEXT NOT NULL,
              delivery_state TEXT,
              reason TEXT,
              batch_id TEXT,
              reply_id TEXT,
              manual_required INTEGER NOT NULL DEFAULT 0,
              promoted_from TEXT,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workflow_batch (
              batch_id TEXT PRIMARY KEY,
              account_key TEXT NOT NULL,
              conversation_key TEXT NOT NULL,
              event_ids_json TEXT NOT NULL,
              content TEXT NOT NULL,
              state TEXT NOT NULL,
              delivery_state TEXT,
              provider_status TEXT,
              action TEXT,
              trace_id TEXT,
              latency_ms REAL,
              reason TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workflow_reply (
              reply_id TEXT PRIMARY KEY,
              batch_id TEXT NOT NULL,
              event_ids_json TEXT NOT NULL,
              content TEXT,
              action TEXT,
              status TEXT NOT NULL,
              delivery_state TEXT,
              trace_id TEXT,
              assistant_message_id TEXT,
              sr_user_message_id TEXT,
              user_id TEXT,
              conversation_id TEXT,
              client_send_id TEXT,
              send_status TEXT,
              send_evidence_json TEXT,
              sent_at TEXT,
              target_thread_id TEXT,
              created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workflow_queue_state (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              paused_reason TEXT,
              approval_required INTEGER NOT NULL DEFAULT 0,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS diagnostic_state (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              exception_baseline_at TEXT,
              pending_baseline_at TEXT,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS workflow_risk (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              event_id TEXT,
              allowed INTEGER NOT NULL,
              reason TEXT NOT NULL,
              requires_manual INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL
            );
            """
        )
        self._ensure_reply_columns()
        self._ensure_event_columns()
        self._ensure_queue_columns()
        self.db.execute("INSERT OR IGNORE INTO workflow_queue_state(id,paused_reason,approval_required,updated_at) VALUES(1,NULL,0,?)",
                        (self._now(),))
        self.db.execute("INSERT OR IGNORE INTO diagnostic_state(id,exception_baseline_at,updated_at) VALUES(1,NULL,?)",
                        (self._now(),))
        self._ensure_diagnostic_columns()
        self.db.commit()

    def _ensure_event_columns(self) -> None:
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(workflow_event)").fetchall()}
        if "promoted_from" not in cols:
            self.db.execute("ALTER TABLE workflow_event ADD COLUMN promoted_from TEXT")

    def _ensure_queue_columns(self) -> None:
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(workflow_queue_state)").fetchall()}
        if "approval_required" not in cols:
            self.db.execute("ALTER TABLE workflow_queue_state ADD COLUMN approval_required INTEGER NOT NULL DEFAULT 0")

    def _ensure_reply_columns(self) -> None:
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(workflow_reply)").fetchall()}
        for column in ("assistant_message_id", "sr_user_message_id", "user_id", "conversation_id",
                       "client_send_id", "send_status", "send_evidence_json", "sent_at",
                       "target_thread_id"):
            if column not in cols:
                self.db.execute(f"ALTER TABLE workflow_reply ADD COLUMN {column} TEXT")

    @staticmethod
    def _now() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def save_event(self, event: p.MessageEvent, state: str, delivery_state: str | None = None,
                   reason: str | None = None, batch_id: str | None = None,
                   reply_id: str | None = None, manual_required: bool = False) -> None:
        self.db.execute(
            """INSERT INTO workflow_event(event_id,account_key,conversation_key,state,delivery_state,
               reason,batch_id,reply_id,manual_required,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(event_id) DO UPDATE SET state=excluded.state,
               delivery_state=excluded.delivery_state, reason=excluded.reason,
               batch_id=excluded.batch_id, reply_id=excluded.reply_id,
               manual_required=excluded.manual_required, updated_at=excluded.updated_at""",
            (event.event_id, event.account_key, event.conversation_key, state, delivery_state,
             reason, batch_id, reply_id, 1 if manual_required else 0, self._now()),
        )
        self.db.commit()

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM workflow_event WHERE event_id=?", (event_id,)).fetchone()
        return dict(row) if row else None

    def list_events(self, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if state:
            rows = self.db.execute("SELECT * FROM workflow_event WHERE state=? ORDER BY updated_at DESC LIMIT ?", (state, limit)).fetchall()
        else:
            rows = self.db.execute("SELECT * FROM workflow_event ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def save_batch(self, batch: Batch, state: str, delivery_state: str | None = None,
                   provider_status: str | None = None, action: str | None = None,
                   trace_id: str | None = None, latency_ms: float | None = None,
                   reason: str | None = None) -> None:
        now = self._now()
        self.db.execute(
            """INSERT INTO workflow_batch(batch_id,account_key,conversation_key,event_ids_json,content,
               state,delivery_state,provider_status,action,trace_id,latency_ms,reason,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(batch_id) DO UPDATE SET state=excluded.state,
               delivery_state=excluded.delivery_state, provider_status=excluded.provider_status,
               action=excluded.action, trace_id=excluded.trace_id, latency_ms=excluded.latency_ms,
               reason=excluded.reason, updated_at=excluded.updated_at""",
            (batch.batch_id, batch.account_key, batch.conversation_key,
             json.dumps([e.event_id for e in batch.events]), batch.content, state,
             delivery_state, provider_status, action, trace_id, latency_ms, reason, now, now),
        )
        self.db.commit()

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM workflow_batch WHERE batch_id=?", (batch_id,)).fetchone()
        return dict(row) if row else None

    def list_batches(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM workflow_batch ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def save_reply(self, reply_id: str, batch: Batch, reply: ProviderReply) -> None:
        assistant_id = (reply.assistant_message or {}).get("id")
        sr_user_message_id = (reply.user_message or {}).get("id")
        target_thread_id = self._thread_from_values("", batch.conversation_key)
        for event in batch.events:
            target_thread_id = target_thread_id or self._thread_from_values(
                str((event.sender or {}).get("id") or ""), batch.conversation_key)
            if target_thread_id:
                break
        self.db.execute(
            "INSERT OR REPLACE INTO workflow_reply(reply_id,batch_id,event_ids_json,content,action,status,"
            "delivery_state,trace_id,assistant_message_id,sr_user_message_id,user_id,conversation_id,"
            "target_thread_id,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (reply_id, batch.batch_id, json.dumps([e.event_id for e in batch.events]),
             reply.content, reply.action, reply.status, reply.delivery_state, reply.trace_id,
             assistant_id, sr_user_message_id, reply.user_id, reply.conversation_id,
             target_thread_id, self._now()),
        )
        self.db.commit()

    def get_reply(self, reply_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM workflow_reply WHERE reply_id=?", (reply_id,)).fetchone()
        return dict(row) if row else None

    def begin_send(self, reply_id: str, client_send_id: str) -> bool:
        cursor = self.db.execute(
            "UPDATE workflow_reply SET client_send_id=?, send_status='PENDING_SEND' "
            "WHERE reply_id=? AND delivery_state='GENERATED' "
            "AND (send_status IS NULL OR send_status='FAILED' OR send_status='DRY_RUN' OR send_status='QUEUED' OR send_status='CLAIMED')",
            (client_send_id, reply_id),
        )
        self.db.commit()
        return cursor.rowcount == 1

    def finish_send(self, reply_id: str, status: str, evidence: dict[str, Any] | None = None) -> None:
        self.db.execute(
            "UPDATE workflow_reply SET send_status=?, send_evidence_json=?, sent_at=? "
            "WHERE reply_id=?",
            (status, json.dumps(evidence or {}, ensure_ascii=False),
             time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), reply_id),
        )
        self.db.commit()

    def list_replies(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM workflow_reply ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    def add_risk(self, event_id: str | None, allowed: bool, reason: str, requires_manual: bool) -> None:
        self.db.execute(
            "INSERT INTO workflow_risk(event_id,allowed,reason,requires_manual,created_at) VALUES(?,?,?,?,?)",
            (event_id, 1 if allowed else 0, reason, 1 if requires_manual else 0, self._now()),
        )
        self.db.commit()

    def list_risks(self, limit: int = 100) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM workflow_risk ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _thread_from_values(sender_id: str, conversation_key: str) -> str | None:
        sender_id = str(sender_id or "")
        if sender_id.startswith("fb-thread:") and sender_id[len("fb-thread:"):].isdigit():
            return sender_id[len("fb-thread:"):]
        key = str(conversation_key or "")
        if key.startswith("fb-thread-") and key[len("fb-thread-"):].isdigit():
            return key[len("fb-thread-"):]
        return None

    def backfill_target_threads(self) -> None:
        rows = self.db.execute(
            "SELECT reply_id,event_ids_json FROM workflow_reply WHERE target_thread_id IS NULL"
        ).fetchall()
        for row in rows:
            try:
                ids = json.loads(row["event_ids_json"])
            except Exception:
                continue
            if not ids:
                continue
            event = self.db.execute(
                "SELECT event_json FROM event WHERE event_id IN ("
                + ",".join("?" for _ in ids) + ") LIMIT 1", ids
            ).fetchone()
            if not event:
                continue
            event_obj = json.loads(event["event_json"])
            sender = (event_obj.get("sender") or {}).get("id") or ""
            target = self._thread_from_values(str(sender), event_obj.get("conversation_key") or "")
            if target:
                self.db.execute("UPDATE workflow_reply SET target_thread_id=? WHERE reply_id=?",
                                (target, row["reply_id"]))
        self.db.commit()

    def mark_queued(self, reply_id: str) -> bool:
        cursor = self.db.execute(
            "UPDATE workflow_reply SET send_status='QUEUED' "
            "WHERE reply_id=? AND delivery_state='GENERATED' "
            "AND (send_status IS NULL OR send_status IN ('FAILED','DRY_RUN'))",
            (reply_id,),
        )
        self.db.commit()
        return cursor.rowcount == 1

    def next_queued(self) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT reply_id, created_at FROM workflow_reply WHERE send_status='QUEUED' "
            "ORDER BY created_at ASC, rowid ASC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None

    def claim_next_queued(self) -> dict[str, Any] | None:
        """Atomically move the oldest QUEUED reply to CLAIMED.

        The transaction prevents two workers from claiming the same outbox row.
        If the process dies after claiming, recovery turns CLAIMED into UNKNOWN.
        """
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute(
                "SELECT reply_id, created_at FROM workflow_reply WHERE send_status='QUEUED' "
                "ORDER BY created_at ASC, rowid ASC LIMIT 1"
            ).fetchone()
            if not row:
                self.db.commit()
                return None
            cursor = self.db.execute(
                "UPDATE workflow_reply SET send_status='CLAIMED' "
                "WHERE reply_id=? AND send_status='QUEUED'",
                (row["reply_id"],),
            )
            if cursor.rowcount != 1:
                self.db.rollback()
                return None
            self.db.commit()
            return dict(row)
        except Exception:
            self.db.rollback()
            raise

    def send_approval_required(self) -> bool:
        row = self.db.execute("SELECT approval_required FROM workflow_queue_state WHERE id=1").fetchone()
        return bool(row and row["approval_required"])

    def set_send_approval(self, required: bool) -> None:
        self.db.execute("UPDATE workflow_queue_state SET approval_required=?, updated_at=? WHERE id=1",
                        (1 if required else 0, self._now()))
        self.db.commit()

    def mark_pending_approval(self, reply_id: str) -> bool:
        cursor = self.db.execute(
            "UPDATE workflow_reply SET send_status='PENDING_APPROVAL' "
            "WHERE reply_id=? AND delivery_state='GENERATED' "
            "AND (send_status IS NULL OR send_status IN ('FAILED','DRY_RUN'))",
            (reply_id,),
        )
        self.db.commit()
        return cursor.rowcount == 1

    def approve_pending(self, reply_id: str) -> bool:
        cursor = self.db.execute(
            "UPDATE workflow_reply SET send_status='QUEUED' "
            "WHERE reply_id=? AND send_status='PENDING_APPROVAL' AND delivery_state='GENERATED'",
            (reply_id,),
        )
        self.db.commit()
        return cursor.rowcount == 1

    def reject_pending(self, reply_id: str, reason: str) -> bool:
        reply = self.get_reply(reply_id)
        if not reply or reply.get("send_status") != "PENDING_APPROVAL":
            return False
        evidence = {"status": "FAILED", "reason": "OPERATOR_REJECTED",
                    "operatorReason": reason or "operator_rejected",
                    "rejectedAt": self._now()}
        self.db.execute(
            "UPDATE workflow_reply SET send_status='FAILED', sent_at=NULL, send_evidence_json=? "
            "WHERE reply_id=?",
            (json.dumps(evidence), reply_id),
        )
        self.db.commit()
        return True

    def pending_approval_count(self) -> int:
        row = self.db.execute("SELECT COUNT(*) c FROM workflow_reply WHERE send_status='PENDING_APPROVAL'").fetchone()
        return int(row["c"]) if row else 0

    def _ensure_diagnostic_columns(self) -> None:
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(diagnostic_state)").fetchall()}
        if "pending_baseline_at" not in cols:
            self.db.execute("ALTER TABLE diagnostic_state ADD COLUMN pending_baseline_at TEXT")

    def pending_baseline(self) -> str | None:
        row = self.db.execute(
            "SELECT pending_baseline_at FROM diagnostic_state WHERE id=1"
        ).fetchone()
        return row["pending_baseline_at"] if row and row["pending_baseline_at"] else None

    def clear_pending_baseline(self) -> str:
        now = self._now()
        self.db.execute(
            "UPDATE diagnostic_state SET pending_baseline_at=?, updated_at=? WHERE id=1",
            (now, now),
        )
        self.db.commit()
        return now

    def exception_baseline(self) -> str | None:
        row = self.db.execute(
            "SELECT exception_baseline_at FROM diagnostic_state WHERE id=1"
        ).fetchone()
        return row["exception_baseline_at"] if row and row["exception_baseline_at"] else None

    def clear_exception_baseline(self) -> str:
        now = self._now()
        self.db.execute(
            "UPDATE diagnostic_state SET exception_baseline_at=?, updated_at=? WHERE id=1",
            (now, now),
        )
        self.db.commit()
        return now

    def queue_paused(self) -> str | None:
        row = self.db.execute("SELECT paused_reason FROM workflow_queue_state WHERE id=1").fetchone()
        return row["paused_reason"] if row and row["paused_reason"] else None

    def pause_queue(self, reason: str) -> None:
        self.db.execute("UPDATE workflow_queue_state SET paused_reason=?, updated_at=? WHERE id=1",
                        (reason, self._now()))
        self.db.commit()

    def resume_queue(self) -> None:
        self.db.execute("UPDATE workflow_queue_state SET paused_reason=NULL, updated_at=? WHERE id=1",
                        (self._now(),))
        self.db.commit()

    def queued_count(self) -> int:
        row = self.db.execute("SELECT COUNT(*) c FROM workflow_reply WHERE send_status='QUEUED'").fetchone()
        return int(row["c"]) if row else 0

    def mark_promoted_from(self, observed_event_id: str, promoted_event_id: str) -> None:
        self.db.execute("UPDATE workflow_event SET promoted_from=? WHERE event_id=?",
                        (promoted_event_id, observed_event_id))
        self.db.commit()

    def mark_inflight_send_unknown(self) -> None:
        self.db.execute("UPDATE workflow_reply SET send_status='UNKNOWN' "
                        "WHERE send_status IN ('CLAIMED','PENDING_SEND','SENDING')")
        self.db.commit()

    def mark_processing_unknown(self) -> None:
        self.db.execute("UPDATE workflow_event SET state='UNKNOWN', reason='RECOVERED_IN_FLIGHT' WHERE state='PROCESSING'")
        self.db.execute("UPDATE workflow_batch SET state='UNKNOWN', reason='RECOVERED_IN_FLIGHT' WHERE state='PROCESSING'")
        self.db.commit()


@dataclass
class IngestResult:
    event_id: str
    state: str
    delivery_state: str | None
    duplicate: bool
    buffered: bool
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BatchResult:
    batch_id: str
    state: str
    delivery_state: str | None
    provider_status: str
    action: str | None
    reply_text: str | None
    trace_id: str | None
    latency_ms: float | None
    from_cache: bool = False
    manual_required: bool = False
    error: str | None = None
    conversation_key: str = ""
    debounce_wait_ms: float | None = None
    queue_wait_ms: float | None = None
    processing_ms: float | None = None
    http_ms: float | None = None
    ai_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class WorkflowEngine:
    def __init__(self, db_path: str | Path = "runtime/p05_workflow.sqlite3",
                 provider: ReplyProvider | None = None,
                 config: WorkflowConfig | None = None,
                 risk_snapshot: RiskSnapshot | None = None,
                 clock: Callable[[], float] | None = None,
                 send_jitter_min_seconds: float = 0.0,
                 send_jitter_max_seconds: float = 0.0):
        self.config = config or WorkflowConfig()
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.provider = provider or MockReplyProvider()
        self.delivery_gate = DeliveryGate()
        self.send_quota = PlatformSendQuota(self.db_path.with_name("send_quota.sqlite3"))
        if isinstance(self.provider, HttpReplyProvider) and risk_snapshot is None:
            # HTTP production calls stay closed until an explicit window/permission is supplied.
            risk_snapshot = RiskSnapshot(platform_window_known=False)
        self.risk_snapshot = risk_snapshot or RiskSnapshot(platform_window_known=True)
        self.clock = clock or time.monotonic
        self.event_store = EventStore(self.db_path)
        self.governance_store = GovernanceStore(self.event_store)
        self.store = WorkflowStore(self.event_store)
        self.governor = ConversationGovernor(config=self.config.debounce,
                                             store=self.governance_store, clock=self.clock)
        self.running = False
        # Set by the service from P05_AUTO_SEND_ENABLED. When true, a newly
        # generated reply is automatically submitted to the queue.
        self.auto_send_enabled = False
        self.send_jitter_min_seconds = max(0.0, float(send_jitter_min_seconds))
        self.send_jitter_max_seconds = max(self.send_jitter_min_seconds, float(send_jitter_max_seconds))
        self._next_send_at = 0.0
        self.lock = threading.RLock()
        self.provider_calls = 0
        self.duplicate_count = 0
        self.logs: deque[dict[str, Any]] = deque(maxlen=500)
        self.store.mark_processing_unknown()
        self.store.mark_inflight_send_unknown()
        self.store.backfill_target_threads()
        self.governor.restore()
        self._mark_restored_buffering()

    def _log(self, kind: str, **data: Any) -> None:
        self.logs.append({"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                          "kind": kind, **data})

    def _mark_restored_buffering(self) -> None:
        for state in self.governor.states.values():
            for event in state.pending:
                existing = self.store.get_event(event.event_id)
                if not existing:
                    self.store.save_event(event, WorkflowState.BUFFERING, reason="RESTORED")

    def start(self) -> dict[str, Any]:
        with self.lock:
            self.running = True
            for state in self.governor.states.values():
                if state.stopped:
                    self.governor.resume(state.account_key, state.conversation_key)
            self._log("experiment_started")
            return self.status()

    def stop(self, reason: str = "experiment_stop") -> dict[str, Any]:
        with self.lock:
            return self._stop_locked(reason)

    def _stop_locked(self, reason: str) -> dict[str, Any]:
        self.running = False
        for key, state in list(self.governor.states.items()):
            for event in list(state.pending):
                self.store.save_event(event, WorkflowState.SUPPRESSED,
                                      delivery_state="SUPPRESSED", reason=reason)
            self.governor.stop(key[0], key[1], reason)
        for row in self.store.list_events(state=WorkflowState.BUFFERING, limit=500):
            self._save_event_row(row, WorkflowState.SUPPRESSED, "SUPPRESSED", reason)
        self._log("experiment_stopped", reason=reason)
        return self.status()

    # alias for row-based updates
    def _save_event_row(self, row: dict[str, Any], state: str, delivery_state: str | None = None,
                        reason: str | None = None) -> None:
        self.store.db.execute(
            "UPDATE workflow_event SET state=?, delivery_state=?, reason=?, updated_at=? WHERE event_id=?",
            (state, delivery_state, reason, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), row["event_id"]),
        )
        self.store.db.commit()

    def _ensure_synthetic_identity(self, account_key: str, conversation_key: str,
                                   user_key: str) -> p.IdentityMap:
        try:
            self.event_store.resolve_identity("user", account_key, user_key)
        except p.IdentityError:
            self.event_store.bind_identity("user", account_key, user_key, self.config.internal_user_id)
        try:
            self.event_store.resolve_identity("conversation", account_key, conversation_key)
        except p.IdentityError:
            self.event_store.bind_identity("conversation", account_key, conversation_key,
                                           self.config.internal_conversation_id)
        return self.event_store.identity_map(account_key)

    def submit_manual(self, content: str, manual_key: str, account_key: str,
                      conversation_key: str, external_user_id: str,
                      display_name: str | None = None, now: float | None = None) -> IngestResult:
        """Operator-entered real message; never labeled as automatic DOM input."""
        if not content.strip():
            raise ValueError("manual content is empty")
        if not manual_key or not account_key or not conversation_key or not external_user_id:
            raise ValueError("manual key/account/thread/external user are required")
        with self.lock:
            # Local MI mapping only; SR user/conversation are resolved by the
            # Integration API's explicit identity binding.
            try:
                self.event_store.resolve_identity("user", account_key, external_user_id)
            except p.IdentityError:
                self.event_store.bind_identity("user", account_key, external_user_id,
                                               "manual:" + external_user_id)
            try:
                self.event_store.resolve_identity("conversation", account_key, conversation_key)
            except p.IdentityError:
                self.event_store.bind_identity("conversation", account_key, conversation_key,
                                               "manual:" + conversation_key)
            raw = p.RawMessage(
                source="manual_assisted",
                account_key=account_key,
                conversation_key=conversation_key,
                content=content,
                direction="inbound",
                external_user_key=external_user_id,
                test_message_key=manual_key,
                observed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            self._log("manual_message_entered", externalUser=external_user_id,
                      conversation=conversation_key, display=display_name)
            return self._ingest_locked(raw, now=now)

    def promote_observed(self, event_id: str, confirmed_by: str | None = None,
                         now: float | None = None) -> IngestResult:
        """Promote one stored, operator-confirmed observed inbound event.

        The body and thread are read from the stored observation; the current
        page is never consulted, so switching chats cannot retarget the message.
        """
        with self.lock:
            observed = self.event_store.get_event_by_id(event_id)
            if observed is None:
                raise ValueError("observed event not found")
            if observed.source != "bitbrowser_dom":
                raise ValueError("only browser-observed events can be promoted")
            tracked = self.store.get_event(event_id)
            if tracked is None or tracked.get("state") != WorkflowState.OBSERVED:
                raise ValueError("observed event is not in OBSERVED state")
            if observed.direction != "inbound":
                raise ValueError("only inbound observed events can be submitted")
            if not observed.content.strip():
                raise ValueError("observed content is empty")
            external = observed.sender.get("id")
            if not external:
                raise ValueError("observed event has no external user key; re-observe the conversation")
            account = observed.account_key
            conversation = observed.conversation_key
            try:
                self.event_store.resolve_identity("user", account, external)
            except p.IdentityError:
                self.event_store.bind_identity("user", account, external, "observed:" + external)
            try:
                self.event_store.resolve_identity("conversation", account, conversation)
            except p.IdentityError:
                self.event_store.bind_identity("conversation", account, conversation,
                                               "observed:" + conversation)
            raw = p.RawMessage(
                source="observed_confirmed",
                account_key=account,
                conversation_key=conversation,
                content=observed.content,
                direction="inbound",
                external_user_key=external,
                source_message_id=observed.source_message_id,
                test_message_key="observe:" + event_id,
                page_title=(observed.raw_ref or {}).get("page", ""),
                page_path_template=(observed.raw_ref or {}).get("path_template", ""),
                observed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            self._log("observed_promoted", observedEventId=event_id,
                      confirmedBy=confirmed_by or "console_operator",
                      conversation=conversation, externalUser=external)
            result = self._ingest_locked(raw, now=now)
            self.store.mark_promoted_from(event_id, result.event_id)
            return result

    def confirm_manual_delivery(self, batch_id: str, assistant_message_id: str,
                                user_id: str, conversation_id: str,
                                generation_attempt: int, reason: str = "operator_confirmed") -> dict:
        """Update SR delivery only after an operator confirms a real manual send."""
        if not isinstance(self.provider, IntegrationReplyProvider):
            raise ValueError("manual delivery confirmation requires IntegrationReplyProvider")
        batch = self.store.get_batch(batch_id)
        if not batch:
            raise ValueError("batch not found")
        event_ids = json.loads(batch["event_ids_json"])
        rows = self.store.db.execute(
            "SELECT event_json FROM event WHERE event_id IN (" + ",".join("?" for _ in event_ids) + ")",
            event_ids,
        ).fetchall()
        sources = {json.loads(r["event_json"]).get("source") for r in rows}
        if not sources or not sources.issubset({"manual_assisted", "observed_confirmed"}):
            raise ValueError("only operator-entered or operator-confirmed observed batches can be manually confirmed")
        result = self.provider.client.confirm_delivery(
            assistant_message_id, "CONFIRMED", reason, generation_attempt,
            user_id, conversation_id,
        )
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self.lock:
            self.store.db.execute(
                "UPDATE workflow_batch SET delivery_state='CONFIRMED', reason=?, updated_at=? "
                "WHERE batch_id=?", (reason, now, batch_id))
            self.store.db.execute(
                "UPDATE workflow_event SET delivery_state='CONFIRMED', reason=?, updated_at=? "
                "WHERE batch_id=?", (reason, now, batch_id))
            self.store.db.execute(
                "UPDATE workflow_reply SET delivery_state='CONFIRMED' WHERE batch_id=?", (batch_id,))
            self.store.db.commit()
            self._log("manual_delivery_confirmed", batchId=batch_id, assistantId=assistant_message_id)
        return result

    def _target_thread_for_batch(self, event_ids: list[str]) -> str | None:
        if not event_ids:
            return None
        row = self.store.db.execute(
            "SELECT event_json FROM event WHERE event_id IN (" + ",".join("?" for _ in event_ids) + ") LIMIT 1",
            event_ids,
        ).fetchone()
        if not row:
            return None
        event = json.loads(row["event_json"])
        sender_id = str((event.get("sender") or {}).get("id") or "")
        return self.store._thread_from_values(sender_id, str(event.get("conversation_key") or ""))

    def queue_state(self) -> dict[str, Any]:
        with self.lock:
            return {"pausedReason": self.store.queue_paused(),
                    "queuedCount": self.store.queued_count(),
                    "approvalRequired": self.store.send_approval_required(),
                    "pendingApprovalCount": self.store.pending_approval_count(),
                    "diagnosticBaselineAt": self.store.exception_baseline(),
                    "diagnosticPendingBaselineAt": self.store.pending_baseline(),
                    "sendJitterMinSeconds": self.send_jitter_min_seconds,
                    "sendJitterMaxSeconds": self.send_jitter_max_seconds,
                    "nextSendInSeconds": max(0.0, round(self._next_send_at - time.monotonic(), 1))}

    def send_queue_items(self, limit: int = 100) -> dict[str, Any]:
        with self.lock:
            rows = self.store.db.execute(
                """SELECT reply_id,batch_id,content,send_status,delivery_state,
                          target_thread_id,user_id,conversation_id,created_at,sent_at,
                          assistant_message_id
                   FROM workflow_reply
                   WHERE send_status IN
                     ('CLAIMED','SENDING','PENDING_SEND','QUEUED','PENDING_APPROVAL',
                      'SENT_UNVERIFIED','UNKNOWN','FAILED')
                   ORDER BY CASE send_status
                     WHEN 'CLAIMED' THEN 1 WHEN 'SENDING' THEN 1
                     WHEN 'PENDING_SEND' THEN 2 WHEN 'PENDING_APPROVAL' THEN 3
                     WHEN 'QUEUED' THEN 4 WHEN 'SENT_UNVERIFIED' THEN 5
                     WHEN 'UNKNOWN' THEN 6 WHEN 'FAILED' THEN 7 ELSE 8 END,
                     created_at ASC
                   LIMIT ?""",
                (max(1, min(limit, 100)),),
            ).fetchall()
            items = []
            for position, row in enumerate(rows, 1):
                item = dict(row)
                item["position"] = position
                items.append(item)
            counts = {
                "queued": sum(1 for r in rows if r["send_status"] == "QUEUED"),
                "sending": sum(1 for r in rows if r["send_status"] in ("CLAIMED", "SENDING", "PENDING_SEND")),
                "pendingApproval": sum(1 for r in rows if r["send_status"] == "PENDING_APPROVAL"),
                "sentUnverified": sum(1 for r in rows if r["send_status"] == "SENT_UNVERIFIED"),
                "unknown": sum(1 for r in rows if r["send_status"] == "UNKNOWN"),
                "failed": sum(1 for r in rows if r["send_status"] == "FAILED"),
            }
            current = next((r for r in items if r["send_status"] in ("CLAIMED", "SENDING", "PENDING_SEND")), None)
            return {
                "current": current,
                "items": items,
                "counts": counts,
                "nextSendInSeconds": max(0.0, round(self._next_send_at - time.monotonic(), 1)),
                "jitter": {"minSeconds": self.send_jitter_min_seconds,
                            "maxSeconds": self.send_jitter_max_seconds},
                "pausedReason": self.store.queue_paused(),
                "approvalRequired": self.store.send_approval_required(),
            }

    def clear_test_records(self) -> dict[str, Any]:
        with self.lock:
            if self.running:
                raise ValueError("请先停止工作流再清理测试记录")
            rows = self.store.db.execute(
                """SELECT event_id FROM event
                   WHERE json_extract(event_json,'$.source') IN ('synthetic','synthetic_batch')
                      OR json_extract(event_json,'$.conversation_key') LIKE 'console_lab%'
                      OR json_extract(event_json,'$.conversation_key') LIKE 'sim-%'
                      OR json_extract(event_json,'$.conversation_key') LIKE 'dryrun-%'
                      OR json_extract(event_json,'$.content') LIKE 'TEST-%'"""
            ).fetchall()
            event_ids = [str(r["event_id"]) for r in rows]
            if not event_ids:
                return {"events": 0, "batches": 0, "replies": 0}
            placeholders = ",".join("?" for _ in event_ids)
            batch_rows = self.store.db.execute(
                f"SELECT DISTINCT batch_id FROM workflow_event WHERE event_id IN ({placeholders}) AND batch_id IS NOT NULL",
                event_ids,
            ).fetchall()
            batch_ids = [str(r["batch_id"]) for r in batch_rows]
            reply_count = 0
            if batch_ids:
                bph = ",".join("?" for _ in batch_ids)
                reply_count = self.store.db.execute(
                    f"SELECT COUNT(*) FROM workflow_reply WHERE batch_id IN ({bph})", batch_ids
                ).fetchone()[0]
                self.store.db.execute(f"DELETE FROM workflow_reply WHERE batch_id IN ({bph})", batch_ids)
                self.store.db.execute(f"DELETE FROM workflow_batch WHERE batch_id IN ({bph})", batch_ids)
                self.store.db.execute(f"DELETE FROM gov_batch WHERE batch_id IN ({bph})", batch_ids)
            self.store.db.execute(f"DELETE FROM workflow_risk WHERE event_id IN ({placeholders})", event_ids)
            self.store.db.execute(f"DELETE FROM workflow_event WHERE event_id IN ({placeholders})", event_ids)
            self.store.db.execute(f"DELETE FROM gov_pending WHERE event_id IN ({placeholders})", event_ids)
            self.store.db.execute(f"DELETE FROM event WHERE event_id IN ({placeholders})", event_ids)
            self.store.db.commit()
            self._log("test_records_cleared", events=len(event_ids), batches=len(batch_ids), replies=reply_count)
            return {"events": len(event_ids), "batches": len(batch_ids), "replies": reply_count}

    def clear_diagnostic_exceptions(self) -> dict[str, Any]:
        with self.lock:
            baseline = self.store.clear_exception_baseline()
            self._log("diagnostic_exceptions_cleared", baselineAt=baseline)
            return {"baselineAt": baseline, "abnormal": 0}

    def clear_diagnostic_pending(self) -> dict[str, Any]:
        with self.lock:
            baseline = self.store.clear_pending_baseline()
            self._log("diagnostic_pending_cleared", baselineAt=baseline)
            return {"baselineAt": baseline, "pending": 0}

    def resume_send_queue(self) -> dict[str, Any]:
        with self.lock:
            self.store.resume_queue()
            self._log("send_queue_resumed")
            return self.queue_state()

    def set_send_approval(self, required: bool) -> dict[str, Any]:
        with self.lock:
            self.store.set_send_approval(required)
            self._log("send_approval_changed", required=bool(required))
            return self.queue_state()

    def enqueue_reply(self, reply_id: str) -> dict[str, Any]:
        with self.lock:
            reply = self.store.get_reply(reply_id)
            if not reply:
                raise ValueError("reply not found")
            if reply.get("delivery_state") != "GENERATED":
                raise ValueError("reply is not in GENERATED state")
            if self.store.send_approval_required():
                if not self.store.mark_pending_approval(reply_id):
                    raise ValueError("reply cannot be submitted for approval in its current state")
                self._log("reply_pending_approval", replyId=reply_id)
                return {"replyId": reply_id, "sendStatus": "PENDING_APPROVAL"}
            if not self.store.mark_queued(reply_id):
                raise ValueError("reply cannot be queued in its current state")
            self._log("reply_queued", replyId=reply_id)
            return {"replyId": reply_id, "sendStatus": "QUEUED"}

    def approve_reply(self, reply_id: str, confirmed_by: str = "console_operator") -> dict[str, Any]:
        with self.lock:
            if not self.store.approve_pending(reply_id):
                raise ValueError("reply is not pending approval")
            self._log("reply_approved", replyId=reply_id, confirmedBy=confirmed_by)
            return self.store.get_reply(reply_id)

    def reject_reply(self, reply_id: str, reason: str = "operator_rejected") -> dict[str, Any]:
        with self.lock:
            if not self.store.reject_pending(reply_id, reason):
                raise ValueError("reply is not pending approval")
            self._log("reply_rejected", replyId=reply_id, reason=reason)
            return self.store.get_reply(reply_id)

    def process_send_queue(self, sender) -> dict[str, Any]:
        """Process at most one queued reply; called by the existing scheduler."""
        with self.lock:
            if not self.running:
                return {"status": "SKIPPED", "reason": "NOT_RUNNING"}
            observer = getattr(sender, "observer", None)
            if observer is None or not getattr(observer, "_status", {}).get("connected"):
                return {"status": "SKIPPED", "reason": "BROWSER_NOT_CONNECTED"}
            paused = self.store.queue_paused()
            if paused:
                return {"status": "PAUSED", "reason": paused}
            wait = self._next_send_at - time.monotonic()
            if wait > 0:
                return {"status": "PACING", "nextInSeconds": round(wait, 1)}
            row = self.store.claim_next_queued()
            if not row:
                return {"status": "IDLE"}
            try:
                result = self.send_reply(str(row["reply_id"]), sender, "send_queue")
            except Exception as exc:
                self.store.finish_send(str(row["reply_id"]), "FAILED",
                                       {"status": "FAILED", "reason": "CLAIMED_SEND_EXCEPTION",
                                        "error": str(exc)})
                self.store.pause_queue("FAILED")
                self._log("send_queue_paused", reason="FAILED", replyId=row["reply_id"])
                return {"status": "FAILED", "reason": "CLAIMED_SEND_EXCEPTION", "error": str(exc)}
            send_status = (result.get("send") or {}).get("status")
            if self.send_jitter_max_seconds > 0:
                self._next_send_at = time.monotonic() + random.uniform(
                    self.send_jitter_min_seconds, self.send_jitter_max_seconds)
            if send_status in ("FAILED", "UNKNOWN"):
                self.store.pause_queue(send_status)
                self._log("send_queue_paused", reason=send_status,
                          replyId=row["reply_id"])
            elif send_status == "SENT_UNVERIFIED" and result.get("deliveryState") != "CONFIRMED":
                self.store.pause_queue("DELIVERY_NOT_CONFIRMED")
                self._log("send_queue_paused", reason="DELIVERY_NOT_CONFIRMED",
                          replyId=row["reply_id"])
            return result

    def mark_reply_not_sent(self, reply_id: str, confirmed_by: str,
                            verified_not_sent: bool, target_thread_id: str | None = None) -> dict[str, Any]:
        if verified_not_sent is not True:
            raise ValueError("必须由操作者确认目标聊天中没有这条消息")
        with self.lock:
            reply = self.store.get_reply(reply_id)
            if not reply:
                raise ValueError("reply not found")
            if reply.get("send_status") != "UNKNOWN":
                raise ValueError("reply is not in UNKNOWN send state")
            try:
                evidence = json.loads(reply.get("send_evidence_json") or "{}")
            except Exception:
                evidence = {}
            error = str(evidence.get("error") or "")
            if evidence.get("reason") != "SEND_EXCEPTION" or "str' object is not callable" not in error:
                raise ValueError("reply is not eligible for pre-send exception release")
            target = (target_thread_id or reply.get("target_thread_id") or "").strip()
            if target and not target.isdigit():
                raise ValueError("targetThreadId must be numeric")
            new_evidence = {
                "status": "FAILED",
                "reason": "PRE_SEND_EXCEPTION",
                "previousReason": evidence.get("reason"),
                "error": error,
                "releasedBy": confirmed_by or "console_operator",
                "releasedAt": self.store._now(),
            }
            self.store.db.execute(
                "UPDATE workflow_reply SET send_status='FAILED', sent_at=NULL, "
                "send_evidence_json=?, target_thread_id=COALESCE(?, target_thread_id) WHERE reply_id=?",
                (json.dumps(new_evidence), target or None, reply_id),
            )
            self.store.db.commit()
            self._log("reply_marked_not_sent", replyId=reply_id,
                      confirmedBy=confirmed_by or "console_operator",
                      targetThreadId=target or None)
            return self.store.get_reply(reply_id)

    def send_reply(self, reply_id: str, sender, confirmed_by: str = "auto_send",
                   dry_run: bool = False) -> dict[str, Any]:
        """Send one existing generated reply through the browser adapter.

        The existing reply row is the outbox record. There is no parallel queue.
        Only a DOM-verified outbound bubble is sent to the existing SR delivery
        endpoint; unknown results never retry.
        """
        with self.lock:
            reply = self.store.get_reply(reply_id)
            if not reply:
                raise ValueError("reply not found")
            if reply.get("delivery_state") != "GENERATED":
                raise ValueError("reply is not in GENERATED state")
            if not dry_run and not self.running:
                raise ValueError("工作流已停止，禁止发送")
            if reply.get("send_status") in ("PENDING_SEND", "SENDING", "SENT_UNVERIFIED", "UNKNOWN"):
                raise ValueError("reply already has an active/unknown send attempt")
            batch = self.store.get_batch(reply["batch_id"])
            if not batch:
                raise ValueError("reply batch not found")
            account_key = batch["account_key"]
            quota_limit = 20
            snapshot = DeliverySnapshot(
                account_authorized=bool(self.risk_snapshot.account_allowed),
                contact_blocked=bool(self.risk_snapshot.contact_blocked),
                control_state=self.risk_snapshot.control_state,
                delivery_state=reply.get("delivery_state"),
                generation_attempt=1,
                expected_attempt=1,
                quota_used=self.send_quota.used(account_key),
                quota_limit=quota_limit,
            )
            decision = self.delivery_gate.preflight(snapshot)
            if not decision.send_allowed:
                raise ValueError(decision.reason)
            client_send_id = reply.get("client_send_id") or ("send:" + reply_id)
            if not self.store.begin_send(reply_id, client_send_id):
                raise ValueError("send intent already exists")
            thread_id = batch["conversation_key"]
            target_thread_id = reply.get("target_thread_id") or self._target_thread_for_batch(
                json.loads(batch["event_ids_json"]))
            content = reply.get("content") or ""
            try:
                result = sender.send(
                    thread_id, content, dry_run=dry_run, target_thread_id=target_thread_id,
                )
            except Exception as exc:
                result = {"status": "UNKNOWN", "reason": "SEND_EXCEPTION",
                          "error": f"{type(exc).__name__}: {exc}"}
            self.store.finish_send(reply_id, result.get("status", "UNKNOWN"), result)
            if not dry_run:
                self.send_quota.record(account_key)
            response = {"replyId": reply_id, "clientSendId": client_send_id,
                        "threadId": thread_id, "send": result}
            if result.get("status") == "SENT_UNVERIFIED" and not dry_run:
                try:
                    delivery = self.confirm_manual_delivery(
                        reply["batch_id"], str(reply["assistant_message_id"]),
                        str(reply["user_id"]), str(reply["conversation_id"]), 1,
                        "BROWSER_DOM_VERIFIED:" + (confirmed_by or "auto_send"),
                    )
                    response["delivery"] = delivery
                    response["deliveryState"] = "CONFIRMED"
                except Exception as exc:
                    response["deliveryError"] = f"{type(exc).__name__}: {exc}"
                    response["deliveryState"] = "GENERATED"
            else:
                response["deliveryState"] = reply.get("delivery_state")
            self._log("reply_send", replyId=reply_id, clientSendId=client_send_id,
                      status=result.get("status"), reason=result.get("reason"))
            return response

    def reconcile_sent(self, reply_id: str, evidence: dict[str, Any],
                       confirmed_by: str = "reconciled") -> dict[str, Any]:
        """Reconcile a previously UNKNOWN browser send after DOM evidence appears."""
        with self.lock:
            reply = self.store.get_reply(reply_id)
            if not reply:
                raise ValueError("reply not found")
            if reply.get("send_status") not in ("UNKNOWN", "DRY_RUN"):
                raise ValueError("reply is not awaiting reconciliation")
            if reply.get("delivery_state") not in ("GENERATED",):
                raise ValueError("reply delivery is not GENERATED")
            if not evidence.get("messageId") and not evidence.get("textHash"):
                raise ValueError("evidence must include messageId or textHash")
            self.store.finish_send(reply_id, "SENT_UNVERIFIED", evidence)
            delivery = self.confirm_manual_delivery(
                reply["batch_id"], str(reply["assistant_message_id"]),
                str(reply["user_id"]), str(reply["conversation_id"]), 1,
                "BROWSER_DOM_RECONCILED:" + confirmed_by,
            )
            self._log("reply_send_reconciled", replyId=reply_id,
                      messageId=evidence.get("messageId"))
            return {"replyId": reply_id, "sendStatus": "SENT_UNVERIFIED",
                    "deliveryState": "CONFIRMED", "delivery": delivery}

    def observe(self, raw: p.RawMessage) -> IngestResult:
        """Read-only browser observation: never enters debounce, RiskGuard or Provider."""
        with self.lock:
            event = self.event_store.get_or_create_event(raw)
            existing = self.store.get_event(event.event_id)
            if existing:
                self.duplicate_count += 1
                self._log("observation_duplicate", eventId=event.event_id)
                return IngestResult(event.event_id, existing["state"], existing.get("delivery_state"),
                                    True, False, "already_observed")
            self.store.save_event(event, WorkflowState.OBSERVED, reason="READ_ONLY_BROWSER")
            self._log("browser_observed", eventId=event.event_id,
                      conversation=event.conversation_key)
            return IngestResult(event.event_id, WorkflowState.OBSERVED, None, False, False,
                                "READ_ONLY_BROWSER")

    def submit_synthetic(self, content: str, test_key: str | None = None,
                         account_key: str | None = None, conversation_key: str | None = None,
                         user_key: str = "p05_synthetic_user", now: float | None = None,
                         batch_mode: bool = False) -> IngestResult:
        with self.lock:
            account = account_key or self.config.account_key
            conversation = conversation_key or self.config.conversation_key
            self._ensure_synthetic_identity(account, conversation, user_key)
            raw = p.RawMessage(
                source="synthetic_batch" if batch_mode else "synthetic",
                account_key=account,
                conversation_key=conversation,
                content=content,
                direction="inbound",
                external_user_key=user_key,
                test_message_key=test_key or f"p05_synthetic_{uuid.uuid4().hex}",
                observed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            )
            return self._ingest_locked(raw, now=now)

    def ingest(self, raw: p.RawMessage, now: float | None = None) -> IngestResult:
        with self.lock:
            return self._ingest_locked(raw, now)

    def _ingest_locked(self, raw: p.RawMessage, now: float | None = None) -> IngestResult:
        event = self.event_store.get_or_create_event(raw)
        existing = self.store.get_event(event.event_id)
        if existing:
            self.duplicate_count += 1
            self._log("event_duplicate", eventId=event.event_id, state=existing["state"])
            return IngestResult(event.event_id, existing["state"], existing.get("delivery_state"),
                                True, False, "already_tracked")
        self.store.save_event(event, WorkflowState.OBSERVED, reason="INGESTED")
        if not event.eligible_for_ai:
            self.store.save_event(event, WorkflowState.SUPPRESSED, "SUPPRESSED", "NOT_ELIGIBLE")
            self._log("event_suppressed", eventId=event.event_id, reason="NOT_ELIGIBLE")
            return IngestResult(event.event_id, WorkflowState.SUPPRESSED, "SUPPRESSED", False, False, "NOT_ELIGIBLE")
        decision = RiskGuard().check(event, self.risk_snapshot)
        self.store.add_risk(event.event_id, decision.allowed, decision.reason, decision.requires_manual)
        if not decision.allowed:
            self.store.save_event(event, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                  decision.reason, manual_required=decision.requires_manual)
            self._log("risk_blocked", eventId=event.event_id, reason=decision.reason)
            return IngestResult(event.event_id, WorkflowState.SUPPRESSED, "SUPPRESSED", False, False, decision.reason)
        added = self.governor.add(event, now=now)
        if not added.accepted:
            state = WorkflowState.SUPPRESSED if added.reason == "stopped" else WorkflowState.SUPPRESSED
            self.store.save_event(event, state, "SUPPRESSED", added.reason)
            return IngestResult(event.event_id, state, "SUPPRESSED", True, False, added.reason)
        self.store.save_event(event, WorkflowState.BUFFERING, reason="DEBOUNCE")
        self._log("event_buffered", eventId=event.event_id, conversation=event.conversation_key)
        return IngestResult(event.event_id, WorkflowState.BUFFERING, None, False, True, "DEBOUNCE")

    def tick(self, now: float | None = None) -> list[BatchResult]:
        with self.lock:
            if not self.running:
                return []
            batches = self.governor.due(now=now)
            if not batches:
                return []
            processed_at = time.perf_counter()
            entries: list[dict[str, Any]] = []
            for batch in batches:
                started = time.perf_counter()
                request, blocked = self._prepare_batch(batch)
                entries.append({"batch": batch, "started": started, "request": request,
                                "blocked": blocked})
                if request is not None:
                    self.provider_calls += 1

        # Provider network calls are deliberately outside self.lock.  A slow
        # timeout in one conversation cannot hold the state lock; different
        # conversations are dispatched concurrently.
        pending = [entry for entry in entries if entry["request"] is not None]
        if pending:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(pending))) as pool:
                futures = {pool.submit(self._provider_call, entry["request"]): entry for entry in pending}
                for future in concurrent.futures.as_completed(futures):
                    entry = futures[future]
                    entry["reply"] = future.result()
                    entry["provider_finished"] = time.perf_counter()

        results: list[BatchResult] = []
        with self.lock:
            for entry in entries:
                batch = entry["batch"]
                if entry["blocked"] is not None:
                    result = entry["blocked"]
                else:
                    result = self._finish_batch(batch, entry.get("reply"))
                state_finished = time.perf_counter()
                provider_finished = entry.get("provider_finished", state_finished)
                if batch.first_pending_at is not None:
                    result.debounce_wait_ms = round(max(0.0, batch.created_at - batch.first_pending_at) * 1000, 3)
                result.queue_wait_ms = round(max(0.0, entry["started"] - processed_at) * 1000, 3)
                result.processing_ms = round(max(0.0, provider_finished - entry["started"]) * 1000, 3)
                results.append(result)
        return results

    def _provider_call(self, request: p.AIRequest) -> ProviderReply:
        try:
            return self.provider.reply(request)
        except Exception as exc:
            return ProviderReply(status=ReplyStatus.ERROR, delivery_state="UNKNOWN",
                                 error=f"{type(exc).__name__}: {exc}")

    def _prepare_batch(self, batch: Batch) -> tuple[p.AIRequest | None, BatchResult | None]:
        event_ids = [e.event_id for e in batch.events]
        for event in batch.events:
            self.store.save_event(event, WorkflowState.PROCESSING, reason="GENERATING",
                                  batch_id=batch.batch_id)
        self.store.save_batch(batch, WorkflowState.PROCESSING, reason="GENERATING")
        self._log("batch_processing", batchId=batch.batch_id, eventIds=event_ids)
        first = batch.events[0]
        decision: RiskDecision = RiskGuard().check(first, self.risk_snapshot)
        self.store.add_risk(first.event_id, decision.allowed, decision.reason, decision.requires_manual)
        if not decision.allowed:
            self.governor.complete(batch, None, None)
            for event in batch.events:
                self.store.save_event(event, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                      decision.reason, batch_id=batch.batch_id,
                                      manual_required=decision.requires_manual)
            self.store.save_batch(batch, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                  reason=decision.reason)
            return None, BatchResult(batch.batch_id, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                     "RISK_BLOCKED", None, None, None, None,
                                     manual_required=decision.requires_manual, error=decision.reason,
                                     conversation_key=batch.conversation_key)
        try:
            request = self.governor.to_ai_request(batch, self.event_store.identity_map(batch.account_key))
        except Exception as exc:
            self.governor.complete(batch, None, None)
            for event in batch.events:
                self.store.save_event(event, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                      "IDENTITY_UNMAPPED", batch_id=batch.batch_id)
            self.store.save_batch(batch, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                  provider_status="IDENTITY_UNMAPPED", reason=str(exc))
            return None, BatchResult(batch.batch_id, WorkflowState.SUPPRESSED, "SUPPRESSED",
                                     "IDENTITY_UNMAPPED", None, None, None, None, error=str(exc),
                                     conversation_key=batch.conversation_key)
        return request, None

    def _finish_batch(self, batch: Batch, provider_reply: ProviderReply | None) -> BatchResult:
        if provider_reply is None:
            provider_reply = ProviderReply(status=ReplyStatus.ERROR, delivery_state="UNKNOWN",
                                           error="provider result missing")
        completion = self.governor.complete(batch, provider_reply.content, provider_reply.action)
        if not completion.output_allowed:
            for event in batch.events:
                self.store.save_event(event, WorkflowState.STALE, "SUPPRESSED",
                                      completion.reason or "stale", batch_id=batch.batch_id)
            self.store.save_batch(batch, WorkflowState.STALE, "SUPPRESSED",
                                  provider_status=provider_reply.status,
                                  action=provider_reply.action, trace_id=provider_reply.trace_id,
                                  latency_ms=provider_reply.latency_ms,
                                  reason=completion.reason or "stale")
            self._log("batch_stale", batchId=batch.batch_id, reason=completion.reason)
            result = BatchResult(batch.batch_id, WorkflowState.STALE, "SUPPRESSED",
                                 provider_reply.status, provider_reply.action, None,
                                 provider_reply.trace_id, provider_reply.latency_ms,
                                 error=completion.reason, conversation_key=batch.conversation_key)
            result.http_ms = provider_reply.http_ms
            result.ai_ms = provider_reply.ai_ms
            return result
        state, delivery, manual = self._map_provider(provider_reply)
        reply_id = "reply_" + batch.batch_id
        if provider_reply.content or provider_reply.status not in (ReplyStatus.TIMEOUT, ReplyStatus.ERROR):
            self.store.save_reply(reply_id, batch, provider_reply)
            batch_only_test = any(getattr(event, "source", "") == "synthetic_batch"
                                  for event in batch.events)
            if state == WorkflowState.GENERATED and self.auto_send_enabled and not batch_only_test:
                try:
                    self.enqueue_reply(reply_id)
                    self._log("reply_auto_enqueued", replyId=reply_id,
                              approvalRequired=self.store.send_approval_required())
                except ValueError as exc:
                    self._log("reply_auto_enqueue_skipped", replyId=reply_id, reason=str(exc))
        for event in batch.events:
            self.store.save_event(event, state, delivery, provider_reply.error,
                                  batch_id=batch.batch_id, reply_id=reply_id,
                                  manual_required=manual)
        self.store.save_batch(batch, state, delivery, provider_reply.status,
                              provider_reply.action, provider_reply.trace_id,
                              provider_reply.latency_ms, provider_reply.error)
        self._log("batch_completed", batchId=batch.batch_id, state=state, provider=provider_reply.status)
        result = BatchResult(batch.batch_id, state, delivery, provider_reply.status,
                             provider_reply.action, provider_reply.content,
                             provider_reply.trace_id, provider_reply.latency_ms,
                             manual_required=manual, error=provider_reply.error,
                             conversation_key=batch.conversation_key)
        result.http_ms = provider_reply.http_ms
        result.ai_ms = provider_reply.ai_ms
        return result

    @staticmethod
    def _map_provider(reply: ProviderReply) -> tuple[str, str | None, bool]:
        if reply.status == ReplyStatus.OK:
            return WorkflowState.GENERATED, "GENERATED", False
        if reply.status in (ReplyStatus.SILENT, ReplyStatus.REFUSED, ReplyStatus.STOPPED):
            return WorkflowState.SUPPRESSED, "SUPPRESSED", False
        if reply.status == ReplyStatus.HANDOFF:
            return WorkflowState.HANDOFF, "SUPPRESSED", True
        if reply.status == ReplyStatus.ENDED:
            return WorkflowState.SUPPRESSED, "SUPPRESSED", False
        if reply.status in (ReplyStatus.TIMEOUT, ReplyStatus.UNKNOWN):
            return WorkflowState.UNKNOWN, "UNKNOWN", False
        return WorkflowState.FAILED, "UNKNOWN", False

    def set_mock_mode(self, mode: str) -> dict[str, Any]:
        with self.lock:
            if not isinstance(self.provider, MockReplyProvider):
                raise ValueError("provider is not MockReplyProvider")
            candidate = MockReplyProvider(mode=mode)
            self.provider.mode = candidate.mode
            self._log("mock_mode_changed", mode=candidate.mode)
            return self.status()

    def status(self) -> dict[str, Any]:
        with self.lock:
            return self._status_locked()

    def _status_locked(self) -> dict[str, Any]:
        pending = []
        for state in self.governor.states.values():
            if state.pending:
                pending.append({
                    "accountKey": state.account_key,
                    "conversationKey": state.conversation_key,
                    "count": len(state.pending),
                    "generating": state.generating,
                    "stopped": state.stopped,
                })
        snapshot = asdict(self.risk_snapshot)
        return {
            "running": self.running,
            "provider": type(self.provider).__name__,
            "providerMode": "MOCK" if isinstance(self.provider, MockReplyProvider) else "HTTP",
            "mockMode": self.provider.mode if isinstance(self.provider, MockReplyProvider) else None,
            "providerCalls": self.provider_calls,
            "duplicateCount": self.duplicate_count,
            "sendJitterMinSeconds": self.send_jitter_min_seconds,
            "sendJitterMaxSeconds": self.send_jitter_max_seconds,
            "nextSendInSeconds": max(0.0, round(self._next_send_at - time.monotonic(), 1)),
            "db": str(self.db_path),
            "config": {
                "silenceSeconds": self.config.debounce.silence_seconds,
                "maxWaitSeconds": self.config.debounce.max_wait_seconds,
                "maxBatch": self.config.debounce.max_batch,
            },
            "pending": pending,
            "eventCounts": self._counts("workflow_event"),
            "batchCounts": self._counts("workflow_batch"),
            "replyCount": self._count("workflow_reply"),
            "riskSnapshot": snapshot,
        }

    def _counts(self, table: str) -> dict[str, int]:
        rows = self.store.db.execute(f"SELECT state, COUNT(*) c FROM {table} GROUP BY state").fetchall()
        return {row["state"]: int(row["c"]) for row in rows}

    def _count(self, table: str) -> int:
        row = self.store.db.execute(f"SELECT COUNT(*) c FROM {table}").fetchone()
        return int(row["c"])

    def browser_status(self) -> dict[str, Any]:
        return {"connected": False, "checked": False,
                "note": "Browser observer is not started in this mock service run."}

    def _enrich_event(self, row: dict[str, Any]) -> dict[str, Any]:
        stored = self.store.db.execute(
            "SELECT event_json FROM event WHERE event_id=?", (row["event_id"],)
        ).fetchone()
        if stored:
            try:
                event = json.loads(stored["event_json"])
                row = {**row, "content": event.get("content"),
                       "direction": event.get("direction"),
                       "source": event.get("source"),
                       "identityConfidence": event.get("identity_confidence"),
                       "dedupe": event.get("dedupe"),
                       "clientMessageId": event.get("client_message_id"),
                       "sourceMessageId": event.get("source_message_id"),
                       "externalUserId": (event.get("sender") or {}).get("id"),
                       "pageTimeText": event.get("page_time_text"),
                       "observedAt": event.get("observed_at"),
                       "promotedFrom": row.get("promoted_from")}
            except Exception:
                pass
        return row

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self.store.get_event(event_id)
            return self._enrich_event(row) if row else None

    def events(self, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            return [self._enrich_event(r) for r in self.store.list_events(state, min(max(limit, 1), 500))]

    def batches(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            return self.store.list_batches(min(max(limit, 1), 500))

    def replies(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            return self.store.list_replies(min(max(limit, 1), 500))

    def risks(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            return self.store.list_risks(min(max(limit, 1), 500))

    def logs_list(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.logs)[-limit:]

    def close(self) -> None:
        self.event_store.close()
