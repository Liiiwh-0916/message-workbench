#!/usr/bin/env python3
"""P03-01R: read TEST-006 from the already-open BitBrowser Facebook page.

Read-only CDP. It never navigates, clicks, sends, reads cookies, or touches
another conversation.
"""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

API = "http://127.0.0.1:54345"
OUT = Path("output")
TARGET_TEXT = "TEST-006"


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
        self.next_id = 0

    def call(self, method: str, params: dict | None = None, session_id: str | None = None) -> dict:
        self.next_id += 1
        message = {"id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        if session_id:
            message["sessionId"] = session_id
        self.ws.send(json.dumps(message))
        while True:
            response = json.loads(self.ws.recv())
            if response.get("id") == self.next_id:
                return response

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


EXPRESSION = r"""
(() => {
  const target = "TEST-006";
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const hits = [];
  let node;
  while ((node = walker.nextNode())) {
    if (node.nodeValue && node.nodeValue.includes(target)) hits.push(node);
    if (hits.length >= 10) break;
  }
  const summarize = (el) => ({
    tag: el.tagName,
    role: el.getAttribute("role"),
    aria: el.getAttribute("aria-label"),
    testid: el.getAttribute("data-testid"),
    messageId: el.getAttribute("data-message-id"),
    dir: el.getAttribute("dir"),
    text: (el.innerText || "").trim().slice(0, 300)
  });
  const chains = hits.slice(0, 3).map((textNode) => {
    const chain = [];
    let el = textNode.parentElement;
    for (let i = 0; i < 8 && el; i++, el = el.parentElement) {
      chain.push(summarize(el));
    }
    return {nodeText: textNode.nodeValue, chain};
  });
  const headings = [...document.querySelectorAll("h1,h2,[role=heading]")]
    .slice(0, 8)
    .map((el) => (el.innerText || "").trim().slice(0, 120))
    .filter(Boolean);
  return {
    title: document.title,
    path: location.pathname,
    readyState: document.readyState,
    hasTarget: hits.length > 0,
    hitCount: hits.length,
    headings,
    chains
  };
})()
"""


def main() -> int:
    result: dict[str, Any] = {"target": TARGET_TEXT, "status": "UNKNOWN"}
    try:
        listing = post("/browser/list", {"page": 0, "pageSize": 100})
        profiles = (listing.get("data") or {}).get("list") or []
        test_profiles = [p for p in profiles if p.get("name") == "TEST"]
        result["profile_candidates"] = len(test_profiles)
        if len(test_profiles) != 1:
            raise RuntimeError(f"expected exactly one TEST profile, got {len(test_profiles)}")
        profile = test_profiles[0]
        result["profile_id"] = profile.get("id")
        opened = post("/browser/open", {"id": profile["id"]})
        if not opened.get("success"):
            raise RuntimeError(f"browser/open failed: {opened}")
        ws = opened["data"]["ws"]
        result["cdp_connected"] = True

        cdp = Cdp(ws)
        try:
            targets = cdp.call("Target.getTargets")
            pages = [
                t for t in targets.get("result", {}).get("targetInfos", [])
                if t.get("type") == "page"
            ]
            result["page_count"] = len(pages)
            result["pages"] = [
                {"title": p.get("title"), "path": p.get("url", "").split("?")[0][:160]}
                for p in pages
            ]
            fb_pages = [
                p for p in pages
                if "facebook.com" in p.get("url", "") and "/messages" in p.get("url", "")
            ]
            if len(fb_pages) != 1:
                raise RuntimeError(f"expected one Facebook Messenger page, got {len(fb_pages)}")
            page = fb_pages[0]
            attached = cdp.call("Target.attachToTarget", {"targetId": page["targetId"], "flatten": True})
            session_id = attached["result"]["sessionId"]
            cdp.call("Runtime.enable", session_id=session_id)
            cdp.call("Page.enable", session_id=session_id)

            value = None
            for _ in range(4):
                response = cdp.call(
                    "Runtime.evaluate",
                    {"expression": EXPRESSION, "returnByValue": True, "awaitPromise": True},
                    session_id=session_id,
                )
                value = response.get("result", {}).get("result", {}).get("value")
                if value and value.get("hasTarget"):
                    break
                time.sleep(0.5)
            result["page"] = {
                "title": page.get("title"),
                "path": page.get("url", "").split("?")[0],
            }
            result["read"] = value
            result["status"] = "PASS" if value and value.get("hasTarget") else "PARTIAL"
        finally:
            cdp.close()
    except Exception as exc:
        result["status"] = "BLOCKED"
        result["error"] = str(exc)
    OUT.mkdir(exist_ok=True)
    (OUT / "p03_01r_read.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
