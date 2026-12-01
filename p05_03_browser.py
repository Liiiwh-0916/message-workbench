#!/usr/bin/env python3
"""P05-03 read-only BitBrowser/CDP observer.

The browser is an external observation source only.  Observed events never
enter debounce, RiskGuard, a ReplyProvider or a platform send path.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from typing import Any

import p03_02b_standardize as p
from p03_03a_dynamic import Cdp, choose_content, conversation_key


def extract_content(text: str, aria: str | None = None) -> str:
    """Prefer the message aria suffix; article text may include the sender name."""
    content = choose_content(text or "")
    label = (aria or "").strip()
    if "：" in label:
        candidate = label.rsplit("：", 1)[-1].strip()
        if candidate and not candidate.startswith("Enter"):
            return candidate[:1500]
    return content
from p05_01_workflow import WorkflowEngine


def thread_id_from_url(url: str) -> str | None:
    match = re.search(r"/messages/(?:e2ee/)?t/([^/?#]+)", url or "")
    return match.group(1) if match else None


INSTALL_SCRIPT = r"""
(() => {
  if (window.__p05c) return {already: true, baseline: window.__p05c.baselineCount};
  const state = {next: 0, seen: new WeakSet(), baselineCount: 0, queue: [], settleUntil: Date.now() + 5000};
  const extract = (el) => {
    const msg = el.querySelector('[data-message-id]') || el;
    const text = (el.innerText || '').trim();
    const aria = [msg.getAttribute('aria-label') || '', el.getAttribute('aria-label') || ''].join(' ').trim();
    const timeMatch = text.match(/\b\d{1,2}:\d{2}\b/);
    const outbound = /(^|[\s，,])你[：:]|你发送了/.test(aria + ' ' + text);
    const hasSenderPrefix = /[：:]/.test(aria) && aria.includes('，');
    return {
      domKey: state.next++,
      role: el.getAttribute('role'),
      messageId: msg.getAttribute('data-message-id') || null,
      text: text.slice(0, 1500),
      aria: aria.slice(0, 400),
      pageTimeText: timeMatch ? timeMatch[0] : null,
      direction: outbound ? 'outbound' : (hasSenderPrefix ? 'inbound' : 'unknown')
    };
  };
  const scan = (initial) => {
    document.querySelectorAll('[role="article"]').forEach((el) => {
      if (state.seen.has(el)) return;
      state.seen.add(el);
      const rec = extract(el);
      if (initial) {
        state.baselineCount++;
        return;
      }
      rec.observedAt = new Date().toISOString();
      if (Date.now() < state.settleUntil) {
        rec.uncertainBaseline = true;
        state.queue.push(rec);
        return;
      }
      state.queue.push(rec);
    });
  };
  scan(true);
  const observer = new MutationObserver(() => scan(false));
  observer.observe(document.body, {subtree: true, childList: true, characterData: true});
  const latest = () => {
    const list = document.querySelectorAll('[role="article"]');
    if (!list.length) return null;
    const rec = extract(list[list.length - 1]);
    rec.observedAt = new Date().toISOString();
    return rec;
  };
  window.__p05c = {
    drain: () => { const q = state.queue.slice(); state.queue.length = 0; return q; },
    latest,
    baselineCount: state.baselineCount
  };
  return {installed: true, baseline: state.baselineCount};
})()
"""


class BrowserObserver:
    def __init__(self, engine: WorkflowEngine, api: str = "http://127.0.0.1:54345",
                 profile_name: str = "TEST", account_key: str = "fb_test_account",
                 interval: float = 0.6):
        self.engine = engine
        self.api = api.rstrip("/")
        self.profile_name = profile_name
        self.account_key = account_key
        self.interval = interval
        self.lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._cdp: Cdp | None = None
        self._session: str | None = None
        self._profile_id: str | None = None
        self._page: dict[str, Any] | None = None
        self._target_id: str | None = None
        self._status: dict[str, Any] = {
            "connected": False,
            "observerRunning": False,
            "profile": profile_name,
            "pageTitle": None,
            "pagePathTemplate": None,
            "conversationKey": None,
            "threadId": None,
            "baselineCount": 0,
            "observedCount": 0,
            "lastObservedAt": None,
            "lastEventId": None,
            "settleUncertainCount": 0,
            "pausedReason": None,
            "error": None,
            "dataSource": "OBSERVED",
        }

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            self.api + path, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode())

    def _evaluate(self, expression: str) -> Any:
        if not self._cdp or not self._session:
            raise RuntimeError("browser is not connected")
        response = self._cdp.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
            session_id=self._session,
        )
        inner = response.get("result", {})
        if inner.get("exceptionDetails"):
            raise RuntimeError("page evaluation failed")
        return inner.get("result", {}).get("value")

    @staticmethod
    def _page_path_template(url: str) -> str:
        if "/messages/e2ee/t/" in url:
            return "/messages/e2ee/t/{thread_id}"
        if "/messages/t/" in url:
            return "/messages/t/{thread_id}"
        return "/messages/{path}"

    def _safety_check(self, page_info: dict[str, Any]) -> str | None:
        url = str(page_info.get("url") or "").lower()
        text = str(page_info.get("text") or "")
        if any(token in url for token in ("/login", "/checkpoint", "/two_step", "/recover")):
            return "SECURITY_OR_LOGIN_REQUIRED"
        blocked_text = (
            "安全验证", "确认你的身份", "请输入验证码", "账号受限",
            "account restricted", "suspicious activity", "confirm your identity",
        )
        if any(token.lower() in text.lower() for token in blocked_text):
            return "SECURITY_OR_LOGIN_REQUIRED"
        return None

    def connect(self) -> dict[str, Any]:
        with self.lock:
            if self._status["observerRunning"]:
                return self.status()
            self._status.update({"error": None, "pausedReason": None})
            try:
                listing = self._post("/browser/list", {"page": 0, "pageSize": 100})
                profiles = [x for x in ((listing.get("data") or {}).get("list") or [])
                            if x.get("name") == self.profile_name]
                if len(profiles) != 1:
                    raise RuntimeError(f"expected one {self.profile_name} profile, got {len(profiles)}")
                profile = profiles[0]
                self._profile_id = str(profile.get("id"))
                opened = self._post("/browser/open", {"id": profile["id"]})
                self._cdp = Cdp(opened["data"]["ws"])
                targets = self._cdp.call("Target.getTargets")["result"]["targetInfos"]
                pages = [t for t in targets
                         if t.get("type") == "page"
                         and "facebook.com" in t.get("url", "")
                         and "/messages" in t.get("url", "")]
                if len(pages) != 1:
                    raise RuntimeError(f"expected one Messenger page, got {len(pages)}")
                page = pages[0]
                self._page = page
                self._target_id = page["targetId"]
                self._session = self._cdp.call(
                    "Target.attachToTarget",
                    {"targetId": page["targetId"], "flatten": True},
                )["result"]["sessionId"]
                self._cdp.call("Runtime.enable", session_id=self._session)
                installed = self._cdp.call(
                    "Runtime.evaluate",
                    {"expression": INSTALL_SCRIPT, "returnByValue": True},
                    session_id=self._session,
                )
                inner = installed.get("result", {})
                value = inner.get("result", {}).get("value") or {}
                if not value or not value.get("installed") and not value.get("already"):
                    raise RuntimeError("observer installation failed")
                page_info = self._evaluate(
                    "({title: document.title, url: location.href, "
                    "text: (document.body ? document.body.innerText.slice(0, 5000) : '')})"
                ) or {}
                reason = self._safety_check(page_info)
                if reason:
                    raise PermissionError(reason)
                url = str(page_info.get("url") or page.get("url") or "")
                self._status.update({
                    "connected": True,
                    "observerRunning": True,
                    "profile": self.profile_name,
                    "pageTitle": page_info.get("title") or page.get("title"),
                    "pagePathTemplate": self._page_path_template(url),
                    "conversationKey": conversation_key(url.split("?")[0]),
                    "threadId": thread_id_from_url(url),
                    "baselineCount": int(value.get("baseline") or 0),
                    "observedCount": 0,
                    "lastObservedAt": None,
                    "lastEventId": None,
                    "settleUncertainCount": 0,
                    "pausedReason": None,
                    "error": None,
                })
                self._capture_latest_after_switch()
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, name="p05-browser-observer", daemon=True)
                self._thread.start()
                self.engine._log("browser_connected", profile=self.profile_name,
                                 baseline=self._status["baselineCount"])
                return self.status()
            except PermissionError as exc:
                self._close_transport()
                self._status.update({"connected": False, "observerRunning": False,
                                     "pausedReason": str(exc), "error": None})
                return self.status()
            except Exception as exc:
                self._close_transport()
                self._status.update({"connected": False, "observerRunning": False,
                                     "error": f"{type(exc).__name__}: {exc}"})
                return self.status()

    def _run(self) -> None:
        retries = 0
        while not self._stop.is_set():
            with self.lock:
                if not self._status["observerRunning"]:
                    break
                try:
                    self._poll_once()
                    retries = 0
                    self._status["error"] = None
                except PermissionError as exc:
                    self._status.update({
                        "connected": False,
                        "observerRunning": False,
                        "pausedReason": str(exc),
                        "error": None,
                    })
                    self._close_transport()
                    self.engine._log("browser_paused_security", reason=str(exc))
                    break
                except Exception as exc:
                    # A navigation/reload destroys the JS execution context.
                    # Retry before declaring the page dead; the embedded
                    # baseline settle window prevents old articles from being
                    # emitted as new observations.
                    retries += 1
                    if retries <= 5:
                        self._status.update({
                            "connected": True,
                            "pausedReason": "PAGE_RELOADING",
                            "error": f"{type(exc).__name__}: {exc}",
                        })
                        self._stop.wait(1.0)
                        continue
                    self._status.update({
                        "connected": False,
                        "observerRunning": False,
                        "pausedReason": "PAGE_CLOSED_OR_DISCONNECTED",
                        "error": f"{type(exc).__name__}: {exc}",
                    })
                    self._close_transport()
                    self.engine._log("browser_disconnected", reason="PAGE_CLOSED_OR_DISCONNECTED")
                    break
            retries = 0
            self._stop.wait(self.interval)

    def _reinject_if_needed(self) -> None:
        present = self._evaluate("typeof window.__p05c !== 'undefined'")
        if present:
            return
        installed = self._evaluate(INSTALL_SCRIPT) or {}
        if installed.get("installed") or installed.get("already"):
            self._status["baselineCount"] = int(installed.get("baseline") or 0)
            self._status["pausedReason"] = "RELOAD_REBASELINED"
            self.engine._log("browser_rebaselined", baseline=self._status["baselineCount"])

    def _ensure_baseline_after_load(self) -> None:
        if int(self._status.get("baselineCount") or 0) != 0:
            return
        articles = self._evaluate("document.querySelectorAll('[role=\"article\"]').length")
        if not articles or int(articles) <= 0:
            return
        self._evaluate("delete window.__p05c")
        installed = self._evaluate(INSTALL_SCRIPT) or {}
        baseline = int(installed.get("baseline") or 0)
        if baseline > 0:
            self._status["baselineCount"] = baseline
            self._status["pausedReason"] = "REBASELINED_AFTER_LOAD"
            self.engine._log("browser_rebaselined_after_load", baseline=baseline)

    def _capture_latest_after_switch(self) -> None:
        """Capture the latest inbound article after a switch/initial baseline.

        Switching into a thread with an already-visible unread message would
        otherwise classify it as baseline history. The operator still has to
        confirm it before it enters SR.
        """
        rec = self._evaluate("window.__p05c && window.__p05c.latest ? window.__p05c.latest() : null")
        if not rec or (rec.get("direction") or "unknown") != "inbound":
            return
        content = extract_content(rec.get("text") or "", rec.get("aria"))
        if not content:
            return
        raw = p.RawMessage(
            source="bitbrowser_dom",
            account_key=self.account_key,
            conversation_key=self._status["conversationKey"] or "dom:unknown",
            content=content,
            external_user_key="fb-thread:" + str(
                self._status.get("threadId") or self._status.get("conversationKey") or "unknown"),
            source_message_id=rec.get("messageId"),
            direction="inbound",
            page_title=self._status.get("pageTitle") or "",
            page_path_template=self._status.get("pagePathTemplate") or "/messages/{path}",
            page_time_text=rec.get("pageTimeText"),
            aria_label=rec.get("aria"),
            role=rec.get("role"),
            dom_hit_count=1,
            observed_at=rec.get("observedAt"),
        )
        result = self.engine.observe(raw)
        if not result.duplicate:
            self._status["observedCount"] = int(self._status.get("observedCount") or 0) + 1
            self._status["lastObservedAt"] = rec.get("observedAt")
            self._status["lastEventId"] = result.event_id
            self.engine._log("browser_switch_capture", eventId=result.event_id,
                             conversation=self._status["conversationKey"],
                             contentLength=len(content))

    def _reset_baseline_for_conversation(self, url: str, page_title: str | None) -> None:
        """Discard the old DOM queue and baseline the new conversation."""
        try:
            self._evaluate("delete window.__p05c")
        except Exception:
            pass
        installed = self._evaluate(INSTALL_SCRIPT) or {}
        self._status.update({
            "conversationKey": conversation_key(url.split("?")[0]),
            "threadId": thread_id_from_url(url),
            "pageTitle": page_title or self._status.get("pageTitle"),
            "pagePathTemplate": self._page_path_template(url),
            "baselineCount": int(installed.get("baseline") or 0),
            "pausedReason": "CONVERSATION_CHANGED",
        })
        self.engine._log("browser_conversation_changed",
                         conversation=self._status["conversationKey"],
                         threadId=self._status["threadId"],
                         baseline=self._status["baselineCount"])
        self._capture_latest_after_switch()

    def _poll_once(self) -> None:
        targets = self._cdp.call("Target.getTargets")["result"]["targetInfos"]
        if not any(t.get("targetId") == self._target_id and t.get("type") == "page" for t in targets):
            raise RuntimeError("page target closed")
        page_info = self._evaluate(
            "({title: document.title, url: location.href, "
            "text: (document.body ? document.body.innerText.slice(0, 5000) : '')})"
        ) or {}
        reason = self._safety_check(page_info)
        if reason:
            raise PermissionError(reason)
        page_url = str(page_info.get("url") or "")
        if page_url:
            new_key = conversation_key(page_url.split("?")[0])
            if new_key != self._status.get("conversationKey"):
                self._reset_baseline_for_conversation(page_url, page_info.get("title"))
        self._reinject_if_needed()
        self._ensure_baseline_after_load()
        count = self._evaluate("window.__p05c ? window.__p05c.baselineCount : null")
        if count is not None:
            self._status["baselineCount"] = int(count)
        article_count = self._evaluate("document.querySelectorAll('[role=\"article\"]').length")
        if self._status.get("observedCount", 0) == 0 and article_count:
            self._status["baselineCount"] = max(int(self._status.get("baselineCount") or 0), int(article_count))
        records = self._evaluate("window.__p05c ? window.__p05c.drain() : []") or []
        for rec in records:
            content = extract_content(rec.get("text") or "", rec.get("aria"))
            if not content:
                continue
            if rec.get("uncertainBaseline"):
                self._status["settleUncertainCount"] += 1
                self.engine._log("browser_settle_uncertain",
                                 textLength=len(content), direction=rec.get("direction"))
                continue
            raw = p.RawMessage(
                source="bitbrowser_dom",
                account_key=self.account_key,
                conversation_key=self._status["conversationKey"] or "dom:unknown",
                content=content,
                external_user_key="fb-thread:" + str(
                    self._status.get("threadId") or self._status.get("conversationKey") or "unknown"),
                source_message_id=rec.get("messageId"),
                direction=rec.get("direction") or "unknown",
                page_title=self._status.get("pageTitle") or "",
                page_path_template=self._status.get("pagePathTemplate") or "/messages/{path}",
                page_time_text=rec.get("pageTimeText"),
                aria_label=rec.get("aria"),
                role=rec.get("role"),
                dom_hit_count=1,
                observed_at=rec.get("observedAt"),
            )
            result = self.engine.observe(raw)
            if not result.duplicate:
                self._status["observedCount"] += 1
                self._status["lastObservedAt"] = rec.get("observedAt") or time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                self._status["lastEventId"] = result.event_id

    def stop(self, reason: str = "manual_stop") -> dict[str, Any]:
        with self.lock:
            self._status.update({"observerRunning": False, "connected": False,
                                 "pausedReason": reason})
            self._stop.set()
            thread = self._thread
            self._close_transport()
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self.engine._log("browser_stopped", reason=reason)
        return self.status()

    def _close_transport(self) -> None:
        if self._cdp:
            self._cdp.close()
        self._cdp = None
        self._session = None

    def status(self) -> dict[str, Any]:
        with self.lock:
            return dict(self._status)
