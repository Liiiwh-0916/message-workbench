#!/usr/bin/env python3
"""P05-01 minimal FastAPI entry for the standalone message-ingestion system."""

from __future__ import annotations

import os
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

# FastAPI is vendored under ./vendor so the service runs without changing the
# environment of the separate smart-reply system.
_VENDOR = Path(__file__).resolve().parent / "vendor"
if _VENDOR.exists():
    sys.path.insert(0, str(_VENDOR))

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from p05_01_workflow import WorkflowEngine, WorkflowState  # noqa: E402
from p05_03_browser import BrowserObserver  # noqa: E402
from p04_02b_risk_guard import RiskSnapshot  # noqa: E402
from p07_02_integration import IntegrationApiError, IntegrationHttpClient, IntegrationReplyProvider  # noqa: E402
from p07_05_browser_sender import BrowserSender  # noqa: E402


class SyntheticMessage(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    testKey: str | None = None
    accountKey: str | None = None
    conversationKey: str | None = None
    userKey: str = "p05_synthetic_user"
    batchMode: bool = False


class ReconcileSendRequest(BaseModel):
    messageId: str | None = None
    textHash: str | None = None
    threadId: str | None = None


class SendReplyRequest(BaseModel):
    confirmedBy: str | None = None
    dryRun: bool = False


class ManualMessageRequest(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    manualKey: str = Field(min_length=1, max_length=64)
    accountKey: str = Field(min_length=1, max_length=120)
    threadKey: str = Field(min_length=1, max_length=200)
    externalUserId: str = Field(min_length=1, max_length=200)
    displayName: str | None = None


class ObservedSubmitRequest(BaseModel):
    confirmedBy: str | None = None


class ManualDeliveryRequest(BaseModel):
    batchId: str
    assistantMessageId: str
    userId: str
    conversationId: str
    generationAttempt: int = 1
    confirmedBy: str | None = None


class TickRequest(BaseModel):
    now: float | None = None


class ControlRequest(BaseModel):
    reason: str | None = None


class MarkNotSentRequest(BaseModel):
    confirmedBy: str = "console_operator"
    verifiedNotSent: bool = False
    targetThreadId: str | None = None


class ApprovalSettingsRequest(BaseModel):
    required: bool


class IntegrationProfileRequest(BaseModel):
    personaId: str
    promptVersion: str
    businessVersionId: str | None = None
    channelId: str | None = None


class TranslateRequest(BaseModel):
    userId: str
    conversationId: str
    messageId: str


class TranslateTextRequest(BaseModel):
    text: str


class ApplyIntegrationProfileRequest(BaseModel):
    threadKey: str


class IntegrationConversationQuery(BaseModel):
    userId: str
    conversationId: str


class ApplyIntegrationConversationRequest(BaseModel):
    userId: str
    conversationId: str


class CreateIntegrationPersonaRequest(BaseModel):
    name: str
    nickname: str
    background: str
    styleProfile: str
    boundaries: str
    channelPolicy: str


class CreateIntegrationBusinessRequest(BaseModel):
    name: str
    displayName: str
    valueProposition: str = ""
    confirmedFacts: str = ""
    prohibitedClaims: str = ""
    defaultContactPurpose: str = ""


class CreateIntegrationChannelRequest(BaseModel):
    name: str
    businessVersionId: str | None = None
    handoffName: str
    handoffGoal: str
    personaId: str | None = None
    contactValue: str | None = None


class RejectSendRequest(BaseModel):
    reason: str = "operator_rejected"


class MockModeRequest(BaseModel):
    mode: str


class WorkflowScheduler:
    """One background tick loop per FastAPI process; idempotent start."""

    def __init__(self, engine: WorkflowEngine, interval: float = 0.5,
                 send_sender=None, auto_send: bool = False):
        self.engine = engine
        self.interval = interval
        self.send_sender = send_sender
        self.auto_send = auto_send
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def start(self) -> bool:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="p05-workflow-ticker", daemon=True)
            self._thread.start()
            return True

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self.engine.running:
                    self.engine.tick()
                    if self.auto_send and self.send_sender is not None:
                        for _ in range(8):
                            result = self.engine.process_send_queue(self.send_sender)
                            if result.get("status") in ("IDLE", "PAUSED", "SKIPPED", "PACING"):
                                break
            except Exception:
                # A scheduler failure must not kill the service; event states remain durable.
                pass
            self._stop.wait(self.interval)

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def status(self) -> dict:
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "intervalSeconds": self.interval,
        }




def _send_jitter_config() -> tuple[float, float]:
    def value(name: str, default: float) -> float:
        try:
            return max(0.0, float(os.getenv(name, str(default))))
        except ValueError:
            return default
    low = value("P05_SEND_JITTER_MIN_SECONDS", 5.0)
    high = value("P05_SEND_JITTER_MAX_SECONDS", 10.0)
    if os.getenv("P05_SEND_JITTER_ENABLED", "true").strip().lower() in ("0", "false", "no", "off"):
        return 0.0, 0.0
    return low, max(low, high)


def _default_engine() -> WorkflowEngine:
    provider_mode = os.getenv("P05_PROVIDER", "MOCK").strip().upper()
    if provider_mode == "INTEGRATION":
        account_key = os.getenv("P05_INTEGRATION_ACCOUNT_KEY", "p07-account")
        client = IntegrationHttpClient(
            os.getenv("P05_INTEGRATION_BASE_URL", "http://127.0.0.1:8082"),
            os.getenv("P05_INTEGRATION_TOKEN", ""),
            float(os.getenv("P05_INTEGRATION_TIMEOUT_SECONDS", "30")),
            account_key=account_key,
        )
        provider = IntegrationReplyProvider(client, account_key)
        return WorkflowEngine(
            os.getenv("P05_DB_PATH", "runtime/p05_workflow.sqlite3"),
            provider=provider,
            risk_snapshot=RiskSnapshot(platform_window_known=True),
            send_jitter_min_seconds=_send_jitter_config()[0],
            send_jitter_max_seconds=_send_jitter_config()[1],
        )
    return WorkflowEngine(os.getenv("P05_DB_PATH", "runtime/p05_workflow.sqlite3"))

def _integration_client(app: FastAPI) -> IntegrationHttpClient:
    provider = getattr(app.state.engine, "provider", None)
    client = getattr(provider, "client", None)
    if not isinstance(client, IntegrationHttpClient):
        raise HTTPException(status_code=400, detail="当前不是 SR 集成模式")
    return client


def create_app(engine: WorkflowEngine | None = None) -> FastAPI:
    app = FastAPI(title="Message Ingestion Workflow", version="0.1.0")
    app.state.engine = engine or _default_engine()
    app.state.browser = BrowserObserver(
        app.state.engine, profile_name=os.getenv("P05_BROWSER_PROFILE", "TEST")
    )
    auto_send_enabled = os.getenv("P05_AUTO_SEND_ENABLED", "false").lower() in ("1", "true", "yes")
    app.state.engine.auto_send_enabled = auto_send_enabled
    app.state.scheduler = WorkflowScheduler(
        app.state.engine,
        send_sender=BrowserSender(app.state.browser),
        auto_send=auto_send_enabled,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        _app.state.scheduler.start()
        try:
            yield
        finally:
            _app.state.scheduler.stop()
            _app.state.browser.stop("server_shutdown")

    app.router.lifespan_context = lifespan

    @app.get("/api/v1/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/api/v1/status")
    def status() -> dict:
        data = app.state.engine.status()
        browser = app.state.browser.status()
        auto_send = os.getenv("P05_AUTO_SEND_ENABLED", "false").lower() in ("1", "true", "yes")
        queue_state = app.state.engine.queue_state()
        data["scheduler"] = app.state.scheduler.status()
        data["browser"] = browser
        data["autoSendEnabled"] = auto_send
        data["queuePausedReason"] = queue_state["pausedReason"]
        data["queuedCount"] = queue_state["queuedCount"]
        data["sendApprovalRequired"] = queue_state["approvalRequired"]
        data["pendingApprovalCount"] = queue_state["pendingApprovalCount"]
        data["diagnosticBaselineAt"] = app.state.engine.store.exception_baseline()
        data["diagnosticPendingBaselineAt"] = app.state.engine.store.pending_baseline()
        data["sendJitterMinSeconds"] = queue_state["sendJitterMinSeconds"]
        data["sendJitterMaxSeconds"] = queue_state["sendJitterMaxSeconds"]
        data["nextSendInSeconds"] = queue_state["nextSendInSeconds"]
        data["capabilities"] = {
            "canStart": not data["running"],
            "canStop": bool(data["running"]),
            "canTick": bool(data["running"]),
            "canPromote": bool(data["running"]),
            "canSend": bool(data["running"] and auto_send),
            "canQueue": bool(auto_send),
            "canResumeQueue": bool(auto_send and queue_state["pausedReason"]),
            "canConfigureSendApproval": bool(auto_send),
            "canApproveSend": bool(queue_state["pendingApprovalCount"]),
            "canObserve": bool(browser.get("connected") and browser.get("observerRunning")),
            "canConnectBrowser": not bool(browser.get("connected")),
        }
        return data

    @app.get("/api/v1/browser/status")
    def browser_status() -> dict:
        return app.state.browser.status()

    @app.post("/api/v1/browser/connect")
    def browser_connect() -> dict:
        return app.state.browser.connect()

    @app.get("/api/v1/integration/options")
    def integration_options() -> dict:
        try:
            return _integration_client(app).options()
        except IntegrationApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/integration/profile")
    def integration_profile() -> dict | None:
        try:
            return _integration_client(app).profile()
        except IntegrationApiError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.put("/api/v1/integration/profile")
    def save_integration_profile(req: IntegrationProfileRequest) -> dict:
        try:
            return _integration_client(app).save_profile(
                req.personaId, req.promptVersion, req.businessVersionId, req.channelId,
            )
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/personas")
    def create_integration_persona(req: CreateIntegrationPersonaRequest) -> dict:
        try:
            return _integration_client(app).create_persona(
                req.name, req.nickname, req.background, req.styleProfile, req.boundaries, req.channelPolicy,
            )
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/businesses")
    def create_integration_business(req: CreateIntegrationBusinessRequest) -> dict:
        try:
            return _integration_client(app).create_business(
                req.name, req.displayName, req.valueProposition, req.confirmedFacts,
                req.prohibitedClaims, req.defaultContactPurpose,
            )
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/channels")
    def create_integration_channel(req: CreateIntegrationChannelRequest) -> dict:
        try:
            return _integration_client(app).create_channel(
                req.name, req.handoffName, req.handoffGoal, req.businessVersionId,
                req.personaId, req.contactValue,
            )
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/translate")
    def translate_message(req: TranslateRequest) -> dict:
        try:
            result = _integration_client(app).translate(
                req.userId, req.conversationId, req.messageId,
            )
            app.state.engine._log("translation_requested", messageId=req.messageId,
                                  cached=bool(result.get("cached")))
            return result
        except IntegrationApiError as exc:
            app.state.engine._log("translation_failed", messageId=req.messageId)
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/translate-text")
    def translate_text(req: TranslateTextRequest) -> dict:
        try:
            return _integration_client(app).translate_text(req.text)
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/integration/conversation-config")
    def integration_conversation_config(userId: str, conversationId: str) -> dict:
        try:
            return _integration_client(app).conversation_config(userId, conversationId)
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/profile/apply-conversation")
    def apply_integration_conversation(req: ApplyIntegrationConversationRequest) -> dict:
        try:
            return _integration_client(app).apply_profile_conversation(
                req.userId, req.conversationId,
            )
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/integration/profile/apply")
    def apply_integration_profile(req: ApplyIntegrationProfileRequest) -> dict:
        try:
            return _integration_client(app).apply_profile(req.threadKey)
        except IntegrationApiError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/browser/disconnect")
    def browser_disconnect(req: ControlRequest | None = None) -> dict:
        return app.state.browser.stop((req.reason if req else None) or "console_disconnect")

    @app.post("/api/v1/experiment/start")
    def start() -> dict:
        data = app.state.engine.start()
        app.state.scheduler.start()
        data["scheduler"] = app.state.scheduler.status()
        return data

    @app.post("/api/v1/experiment/stop")
    def stop(req: ControlRequest | None = None) -> dict:
        reason = (req.reason if req else None) or "experiment_stop"
        data = app.state.engine.stop(reason)
        app.state.scheduler.stop()
        data["browser"] = app.state.browser.stop(reason)
        data["scheduler"] = app.state.scheduler.status()
        return data

    @app.post("/api/v1/provider/mock-mode")
    def mock_mode(req: MockModeRequest) -> dict:
        try:
            data = app.state.engine.set_mock_mode(req.mode)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        data["scheduler"] = app.state.scheduler.status()
        return data

    @app.post("/api/v1/manual/messages")
    def manual_message(req: ManualMessageRequest) -> dict:
        try:
            result = app.state.engine.submit_manual(
                req.content, req.manualKey, req.accountKey, req.threadKey,
                req.externalUserId, req.displayName,
            )
            return result.to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/observed/{event_id}/submit")
    def observed_submit(event_id: str, req: ObservedSubmitRequest | None = None) -> dict:
        try:
            result = app.state.engine.promote_observed(
                event_id, req.confirmedBy if req else "console_operator"
            )
            data = result.to_dict()
            data["observedEventId"] = event_id
            return data
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/settings/send-approval")
    def set_send_approval(req: ApprovalSettingsRequest) -> dict:
        return app.state.engine.set_send_approval(req.required)

    @app.post("/api/v1/diagnostics/clear-exceptions")
    def clear_diagnostic_exceptions() -> dict:
        return app.state.engine.clear_diagnostic_exceptions()

    @app.post("/api/v1/diagnostics/clear-test-records")
    def clear_test_records() -> dict:
        try:
            return app.state.engine.clear_test_records()
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/v1/diagnostics/clear-pending")
    def clear_diagnostic_pending() -> dict:
        return app.state.engine.clear_diagnostic_pending()

    @app.get("/api/v1/send-queue")
    def send_queue() -> dict:
        return app.state.engine.queue_state()

    @app.get("/api/v1/send-queue/items")
    def send_queue_items(limit: int = Query(100, ge=1, le=100)) -> dict:
        return app.state.engine.send_queue_items(limit=limit)

    @app.post("/api/v1/send-queue/resume")
    def resume_send_queue() -> dict:
        if os.getenv("P05_AUTO_SEND_ENABLED", "false").lower() not in ("1", "true", "yes"):
            raise HTTPException(status_code=403, detail="自动发送未启用")
        return app.state.engine.resume_send_queue()

    @app.post("/api/v1/replies/{reply_id}/approve")
    def approve_reply(reply_id: str) -> dict:
        try:
            return app.state.engine.approve_reply(reply_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/replies/{reply_id}/reject")
    def reject_reply(reply_id: str, req: RejectSendRequest | None = None) -> dict:
        try:
            return app.state.engine.reject_reply(reply_id, (req.reason if req else None) or "operator_rejected")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/replies/{reply_id}/mark-not-sent")
    def mark_not_sent(reply_id: str, req: MarkNotSentRequest) -> dict:
        try:
            return app.state.engine.mark_reply_not_sent(
                reply_id, req.confirmedBy, req.verifiedNotSent, req.targetThreadId,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/replies/{reply_id}/queue")
    def queue_reply(reply_id: str) -> dict:
        if os.getenv("P05_AUTO_SEND_ENABLED", "false").lower() not in ("1", "true", "yes"):
            raise HTTPException(status_code=403, detail="自动发送未启用")
        try:
            return app.state.engine.enqueue_reply(reply_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/replies/{reply_id}/send")
    def send_reply(reply_id: str, req: SendReplyRequest | None = None) -> dict:
        if os.getenv("P05_AUTO_SEND_ENABLED", "false").lower() not in ("1", "true", "yes"):
            raise HTTPException(status_code=403, detail="自动发送未启用")
        try:
            result = app.state.engine.send_reply(
                reply_id, BrowserSender(app.state.browser),
                req.confirmedBy if req else "console_operator",
                req.dryRun if req else False,
            )
            return result
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/replies/{reply_id}/reconcile")
    def reconcile_send(reply_id: str, req: ReconcileSendRequest) -> dict:
        if os.getenv("P05_AUTO_SEND_ENABLED", "false").lower() not in ("1", "true", "yes"):
            raise HTTPException(status_code=403, detail="自动发送未启用")
        try:
            return app.state.engine.reconcile_sent(reply_id, req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/manual/delivery")
    def manual_delivery(req: ManualDeliveryRequest) -> dict:
        try:
            result = app.state.engine.confirm_manual_delivery(
                req.batchId, req.assistantMessageId, req.userId, req.conversationId,
                req.generationAttempt, "operator_confirmed" + (f":{req.confirmedBy}" if req.confirmedBy else ""),
            )
            return {"operatorConfirmed": True, "confirmedBy": req.confirmedBy, "result": result}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/synthetic/messages")
    def synthetic(req: SyntheticMessage) -> dict:
        result = app.state.engine.submit_synthetic(
            req.content, test_key=req.testKey, account_key=req.accountKey,
            conversation_key=req.conversationKey, user_key=req.userKey,
            batch_mode=req.batchMode,
        )
        return result.to_dict()

    @app.post("/api/v1/engine/tick")
    def tick(req: TickRequest | None = None) -> dict:
        results = app.state.engine.tick(req.now if req else None)
        return {"processed": len(results), "results": [r.to_dict() for r in results]}

    @app.get("/api/v1/events")
    def events(state: str | None = None, conversationKey: str | None = None,
               limit: int = Query(100, ge=1, le=500)) -> dict:
        rows = app.state.engine.events(state=state, limit=limit)
        if conversationKey:
            rows = [r for r in rows if r["conversation_key"] == conversationKey]
        return {"events": rows, "count": len(rows)}

    @app.get("/api/v1/events/{event_id}")
    def event(event_id: str) -> dict:
        row = app.state.engine.get_event(event_id)
        if not row:
            raise HTTPException(status_code=404, detail="event not found")
        return row

    @app.get("/api/v1/batches")
    def batches(limit: int = Query(100, ge=1, le=500)) -> dict:
        rows = app.state.engine.batches(limit=limit)
        return {"batches": rows, "count": len(rows)}

    @app.get("/api/v1/batches/{batch_id}")
    def batch(batch_id: str) -> dict:
        row = app.state.engine.store.get_batch(batch_id)
        if not row:
            raise HTTPException(status_code=404, detail="batch not found")
        return row

    @app.get("/api/v1/replies")
    def replies(limit: int = Query(100, ge=1, le=500)) -> dict:
        rows = app.state.engine.replies(limit=limit)
        return {"replies": rows, "count": len(rows)}

    @app.get("/api/v1/replies/{reply_id}")
    def reply(reply_id: str) -> dict:
        rows = app.state.engine.store.db.execute(
            "SELECT * FROM workflow_reply WHERE reply_id=?", (reply_id,)
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="reply not found")
        return dict(rows[0])

    @app.get("/api/v1/risk-records")
    def risk_records(limit: int = Query(100, ge=1, le=500)) -> dict:
        rows = app.state.engine.risks(limit=limit)
        return {"riskRecords": rows, "count": len(rows)}

    @app.get("/api/v1/logs")
    def logs(limit: int = Query(100, ge=1, le=500)) -> dict:
        rows = app.state.engine.logs_list(limit=limit)
        return {"logs": rows, "count": len(rows)}

    return app


app = create_app()
