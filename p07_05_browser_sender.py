#!/usr/bin/env python3
"""P08 controlled browser send adapter.

It reuses the existing BrowserObserver/CDP session.  It does not start a new
browser, navigate a list, or bypass platform checks.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from p03_03a_dynamic import conversation_key as conversation_hash
from p05_03_browser import BrowserObserver, extract_content, thread_id_from_url


class BrowserSender:
    def __init__(self, observer: BrowserObserver):
        self.observer = observer

    def _evaluate(self, expression: str):
        return self.observer._evaluate(expression)

    def _send_button(self) -> str | None:
        return self._evaluate(r"""
          (() => {
            const candidates = [...document.querySelectorAll('[role="button"],button')];
            const b = candidates.find((el) => {
              const a = (el.getAttribute('aria-label') || '') + ' ' + (el.innerText || '');
              if (/语音|voice|消息由|Enter，消息|Press Enter/i.test(a)) return false;
              return /^(发送|Send|按 Enter 键发送|Press Enter to send)$/i.test(a.trim());
            });
            if (!b) return null;
            b.click();
            return (b.getAttribute('aria-label') || b.innerText || '').trim();
          })()
        """)

    def _clear(self) -> bool:
        for _ in range(2):
            self._evaluate("(() => { const e=document.querySelector('[contenteditable=\"true\"][role=\"textbox\"]'); if(e)e.focus(); return !!e; })()")
            for typ in ("keyDown", "keyUp"):
                self.observer._cdp.call("Input.dispatchKeyEvent", {
                    "type": typ, "modifiers": 4, "key": "a", "code": "KeyA",
                    "windowsVirtualKeyCode": 65, "nativeVirtualKeyCode": 65,
                }, session_id=self.observer._session)
            self.observer._cdp.call("Input.dispatchKeyEvent", {
                "type": "keyDown", "key": "Backspace", "code": "Backspace",
                "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8,
            }, session_id=self.observer._session)
            self.observer._cdp.call("Input.dispatchKeyEvent", {
                "type": "keyUp", "key": "Backspace", "code": "Backspace",
                "windowsVirtualKeyCode": 8, "nativeVirtualKeyCode": 8,
            }, session_id=self.observer._session)
            time.sleep(0.15)
            text = self._evaluate("document.querySelector('[contenteditable=\"true\"][role=\"textbox\"]')?.innerText || ''")
            if not (text or "").strip():
                return True
        return False

    def _navigate_to_thread(self, target_thread_id: str) -> bool:
        url = f"https://www.facebook.com/messages/e2ee/t/{target_thread_id}"
        try:
            self.observer._cdp.call("Page.navigate", {"url": url},
                                    session_id=self.observer._session)
        except Exception:
            return False
        for _ in range(30):
            time.sleep(0.35)
            current = str(self._evaluate("location.href") or "")
            if thread_id_from_url(current) != target_thread_id:
                continue
            for _ in range(20):
                ready = self._evaluate(
                    '!!document.querySelector(\'[contenteditable="true"][role="textbox"]\')'
                )
                if ready:
                    self.observer._status.update({
                        "conversationKey": conversation_hash(current.split("?")[0]),
                        "threadId": target_thread_id,
                        "pausedReason": "TARGET_NAVIGATED",
                    })
                    return True
                time.sleep(0.25)
            return False
        return False

    def send(self, conversation_key: str, text: str, dry_run: bool = False,
             target_thread_id: str | None = None) -> dict[str, Any]:
        if not text.strip():
            return {"status": "FAILED", "reason": "EMPTY_TEXT"}
        with self.observer.lock:
            try:
                if not self.observer._status.get("connected"):
                    return {"status": "FAILED", "reason": "BROWSER_NOT_CONNECTED"}
                url = str(self._evaluate("location.href") or "")
                current_thread = thread_id_from_url(url)
                if target_thread_id and current_thread != target_thread_id:
                    if not self._navigate_to_thread(target_thread_id):
                        return {"status": "FAILED", "reason": "TARGET_NAVIGATION_FAILED",
                                "expectedThread": target_thread_id, "actualThread": current_thread}
                    url = str(self._evaluate("location.href") or "")
                    current_thread = thread_id_from_url(url)
                current_conversation = conversation_hash(url.split("?")[0])
                if current_conversation != conversation_key and not target_thread_id:
                    return {"status": "FAILED", "reason": "THREAD_MISMATCH",
                            "expected": conversation_key, "actual": current_conversation}
                focus = self._evaluate(
                    "(() => { const e=document.querySelector('[contenteditable=\"true\"][role=\"textbox\"]'); "
                    "if(!e)return false; e.focus(); return true; })()"
                )
                if not focus:
                    return {"status": "FAILED", "reason": "COMPOSER_NOT_FOUND"}
                existing = str(self._evaluate(
                    "document.querySelector('[contenteditable=\"true\"][role=\"textbox\"]')?.innerText || ''"
                ) or "").strip()
                if existing:
                    return {"status": "FAILED", "reason": "COMPOSER_NOT_EMPTY", "existing": existing[:200]}
                self.observer._cdp.call("Input.insertText", {"text": text},
                                        session_id=self.observer._session)
                time.sleep(0.2)
                inserted = str(self._evaluate(
                    "document.querySelector('[contenteditable=\"true\"][role=\"textbox\"]')?.innerText || ''"
                ) or "").strip()
                if text not in inserted:
                    self._clear()
                    return {"status": "FAILED", "reason": "TEXT_INSERT_FAILED", "inserted": inserted[:200]}
                if dry_run:
                    cleared = self._clear()
                    return {"status": "DRY_RUN", "reason": "NOT_SENT",
                            "threadId": current_thread, "conversationKey": conversation_key,
                            "textHash": hashlib.sha256(text.encode()).hexdigest(),
                            "cleared": cleared}
                clicked = self._send_button()
                if not clicked:
                    self._clear()
                    return {"status": "FAILED", "reason": "SEND_BUTTON_NOT_FOUND"}
                # DOM update can lag the click; poll before declaring UNKNOWN.
                article_js = r"""
                  (() => [...document.querySelectorAll('[role="article"]')].slice(-20).map((el) => {
                    const msg = el.querySelector('[data-message-id]') || el;
                    return {text:(el.innerText||'').slice(0,1500),
                            aria:((msg.getAttribute('aria-label')||'') + ' ' + (el.getAttribute('aria-label')||'')).slice(0,500),
                            messageId:msg.getAttribute('data-message-id')||null};
                  }))()
                """
                for _ in range(12):
                    time.sleep(0.8)
                    articles = self._evaluate(article_js) or []
                    for article in reversed(articles):
                        content = extract_content(article.get("text") or "", article.get("aria"))
                        aria = article.get("aria") or ""
                        if content == text and ("你发送" in aria or "You sent" in aria
                                                or "你：" in aria or "You:" in aria):
                            return {"status": "SENT_UNVERIFIED", "reason": "OUTBOUND_BUBBLE_FOUND",
                                    "threadId": current_thread, "conversationKey": conversation_key,
                                    "messageId": article.get("messageId"),
                                    "textHash": hashlib.sha256(text.encode()).hexdigest(),
                                    "evidence": {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                                 "url": url, "button": clicked}}
                return {"status": "UNKNOWN", "reason": "OUTBOUND_BUBBLE_NOT_FOUND",
                        "threadId": current_thread, "conversationKey": conversation_key,
                        "textHash": hashlib.sha256(text.encode()).hexdigest(),
                        "evidence": {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                     "url": url, "button": clicked}}
            except Exception as exc:
                try:
                    self._clear()
                except Exception:
                    pass
                return {"status": "UNKNOWN", "reason": "SEND_EXCEPTION",
                        "error": f"{type(exc).__name__}: {exc}"}
