#!/usr/bin/env python3
"""P03-03A dynamic DOM observation (read-only).

Installs a page-side MutationObserver, marks existing articles as baseline, and
drains only newly added message articles.  It never clicks, navigates, sends,
or reads another conversation.  Real inbound messages still require an
independent sender; this run may legitimately produce no new event.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

import p03_02b_standardize as p
from p03_03a_store import EventStore

API = "http://127.0.0.1:54345"
OUT = Path("output")
STORE = Path("runtime/p03_03a.sqlite3")
DURATION = 15.0


def post(path: str, body: dict[str, Any]) -> dict[str, Any]:
    request = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode())


class Cdp:
    def __init__(self, url: str):
        self.ws = connect(url, max_size=2**26)
        self.n = 0

    def call(self, method: str, params: dict | None = None, session_id: str | None = None) -> dict:
        self.n += 1
        msg = {"id": self.n, "method": method}
        if params is not None:
            msg["params"] = params
        if session_id:
            msg["sessionId"] = session_id
        self.ws.send(json.dumps(msg))
        while True:
            response = json.loads(self.ws.recv())
            if response.get("id") == self.n:
                return response

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


INSTALL = r"""
(() => {
  if (window.__p03a) return {already: true, baseline: window.__p03a.baselineCount};
  const state = {next: 0, seen: new WeakSet(), baselineCount: 0, queue: []};
  const extract = (el) => {
    const text = (el.innerText || '').trim();
    const aria = el.getAttribute('aria-label') || '';
    const timeMatch = text.match(/\b\d{1,2}:\d{2}\b/);
    const outbound = /你发送了|你:/.test(aria + ' ' + text);
    return {
      domKey: state.next++,
      role: el.getAttribute('role'),
      text: text.slice(0, 1500),
      aria: aria.slice(0, 400),
      pageTimeText: timeMatch ? timeMatch[0] : null,
      direction: outbound ? 'outbound' : 'unknown'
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
      state.queue.push(rec);
    });
  };
  scan(true);
  const observer = new MutationObserver(() => scan(false));
  observer.observe(document.body, {subtree: true, childList: true, characterData: true});
  window.__p03a = {
    drain: () => { const q = state.queue.slice(); state.queue.length = 0; return q; },
    baselineCount: state.baselineCount
  };
  return {installed: true, baseline: state.baselineCount};
})()
"""


def conversation_key(path: str) -> str:
    return "dom:" + hashlib.sha256(("p03-03a-salt:" + path).encode()).hexdigest()[:24]


def choose_content(text: str, marker: str = "TEST-") -> str:
    match = re.search(r"TEST-\d+", text)
    if match:
        return match.group(0)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Drop known UI labels, keep the longest remaining line.
    labels = ("你发送了", "你:", "发送于", "分钟前", "Enter，")
    candidates = [line for line in lines if not any(label in line for label in labels)]
    return max(candidates, key=len) if candidates else text.strip()


def main() -> int:
    OUT.mkdir(exist_ok=True)
    STORE.parent.mkdir(exist_ok=True)
    result: dict[str, Any] = {"durationSeconds": DURATION, "status": "UNKNOWN"}
    cdp = None
    store = EventStore(STORE)
    try:
        listing = post("/browser/list", {"page": 0, "pageSize": 100})
        profiles = [x for x in ((listing.get("data") or {}).get("list") or []) if x.get("name") == "TEST"]
        if len(profiles) != 1:
            raise RuntimeError(f"expected one TEST profile, got {len(profiles)}")
        opened = post("/browser/open", {"id": profiles[0]["id"]})
        cdp = Cdp(opened["data"]["ws"])
        targets = cdp.call("Target.getTargets")["result"]["targetInfos"]
        pages = [t for t in targets if t.get("type") == "page" and "facebook.com" in t.get("url", "") and "/messages" in t.get("url", "")]
        if len(pages) != 1:
            raise RuntimeError(f"expected one Messenger page, got {len(pages)}")
        page = pages[0]
        session = cdp.call("Target.attachToTarget", {"targetId": page["targetId"], "flatten": True})["result"]["sessionId"]
        cdp.call("Runtime.enable", session_id=session)
        installed = cdp.call("Runtime.evaluate", {"expression": INSTALL, "returnByValue": True}, session_id=session)
        inner = installed.get("result", {})
        value = inner.get("result", {}).get("value") or {}
        if not value:
            result["installError"] = inner.get("exceptionDetails") or inner
            raise RuntimeError("observer installation failed")
        result["baselineCount"] = value.get("baseline")
        result["pageTitle"] = page.get("title")
        result["pagePathTemplate"] = "/messages/e2ee/t/{thread_id}"
        result["conversationKey"] = conversation_key(page.get("url", "").split("?")[0])

        observed = []
        deadline = time.time() + DURATION
        while time.time() < deadline:
            drained = cdp.call(
                "Runtime.evaluate",
                {"expression": "window.__p03a ? window.__p03a.drain() : []", "returnByValue": True},
                session_id=session,
            )
            records = drained.get("result", {}).get("result", {}).get("value") or []
            for rec in records:
                content = choose_content(rec.get("text") or "")
                raw = p.RawMessage(
                    source="bitbrowser_dom",
                    account_key="fb_test_account",
                    conversation_key=result["conversationKey"],
                    content=content,
                    direction=rec.get("direction") or "unknown",
                    page_title=page.get("title") or "",
                    page_path_template="/messages/e2ee/t/{thread_id}",
                    page_time_text=rec.get("pageTimeText"),
                    aria_label=rec.get("aria"),
                    role=rec.get("role"),
                    dom_hit_count=1,
                    observed_at=rec.get("observedAt"),
                )
                event = store.get_or_create_event(raw)
                observed.append(
                    {
                        "eventId": event.event_id,
                        "direction": event.direction,
                        "identityConfidence": event.identity_confidence,
                        "uncertain": event.dedupe.get("uncertain"),
                        "eligibleForAi": event.eligible_for_ai,
                        "pageTimeText": rec.get("pageTimeText"),
                        "textLength": len(content),
                        "containsTestMarker": bool(re.search(r"TEST-\d+", content)),
                    }
                )
                result.setdefault("events", []).append(observed[-1])
            time.sleep(0.5)

        result["observedCount"] = len(observed)
        result["testMarkerCount"] = sum(1 for x in observed if x["containsTestMarker"])
        if observed:
            result["status"] = "DYNAMIC_EVENTS_OBSERVED"
        else:
            result["status"] = "BASELINE_ONLY_NO_NEW_MESSAGE"
    except Exception as exc:
        result["status"] = "BLOCKED"
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if cdp:
            cdp.close()
        store.close()
    (OUT / "p03_03a_dynamic.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] in ("DYNAMIC_EVENTS_OBSERVED", "BASELINE_ONLY_NO_NEW_MESSAGE") else 1


if __name__ == "__main__":
    raise SystemExit(main())
