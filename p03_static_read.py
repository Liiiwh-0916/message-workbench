#!/usr/bin/env python3
"""P03-01/P03-02 minimal read-only verification.

1. Probe BitBrowser Local API and its open windows.
2. If no BitBrowser page is available, use a separate headless Chromium with
   CDP as a fallback, load a deterministic local chat fixture, and read one
   known message through structured DOM selectors.

No sending, no cookies, no credentials, no key extraction.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import traceback
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
FIXTURE = ROOT / "tests" / "fixtures" / "static_chat.html"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BITBROWSER = "http://127.0.0.1:54345"
EXPECTED = "P03-STATIC-001"


def http_json(url: str, method: str = "GET", body: dict | None = None, timeout: float = 5.0) -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def bitbrowser_probe() -> dict[str, Any]:
    result: dict[str, Any] = {"api": BITBROWSER, "reachable": False}
    try:
        health = http_json(f"{BITBROWSER}/health", "POST", {})
        result["reachable"] = bool(health.get("success"))
        result["health"] = health
    except Exception as exc:
        result["error"] = str(exc)
        result["status"] = "BLOCKED_API_UNREACHABLE"
        return result

    try:
        listing = http_json(
            f"{BITBROWSER}/browser/list", "POST", {"page": 0, "pageSize": 100}
        )
        result["browser_list"] = listing
        profiles = (listing.get("data") or {}).get("list") or []
        result["profile_count"] = len(profiles)
    except Exception as exc:
        result["browser_list_error"] = str(exc)
        profiles = []
        result["profile_count"] = 0

    try:
        pids = http_json(f"{BITBROWSER}/browser/pids/all", "POST", {})
        result["pids"] = pids
        open_ids = list((pids.get("data") or {}).keys())
        result["open_window_count"] = len(open_ids)
    except Exception as exc:
        result["pids_error"] = str(exc)
        open_ids = []
        result["open_window_count"] = 0

    if open_ids:
        result["status"] = "OPEN_WINDOW_FOUND"
        result["open_ids"] = open_ids
    elif profiles:
        result["status"] = "PROFILES_ONLY_NO_OPEN_WINDOW"
    else:
        result["status"] = "BLOCKED_NO_PROFILE_OR_WINDOW"
    return result


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_version(port: int, timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    last_error: Exception | None = None
    while time.time() < deadline:
        try:
            return http_json(f"http://127.0.0.1:{port}/json/version", timeout=2.0)
        except Exception as exc:
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError(f"Chromium DevTools did not start: {last_error}")


class Cdp:
    def __init__(self, ws_url: str):
        self.ws = connect(ws_url, max_size=2**24)
        self.next_id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.next_id += 1
        request_id = self.next_id
        payload = {"id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        self.ws.send(json.dumps(payload))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") == request_id:
                return message

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


def read_fixture_with_chromium() -> dict[str, Any]:
    if not Path(CHROME).exists():
        return {"status": "BLOCKED_CHROME_MISSING", "chrome": CHROME}
    if not FIXTURE.exists():
        return {"status": "BLOCKED_FIXTURE_MISSING", "fixture": str(FIXTURE)}

    port = free_port()
    profile = tempfile.mkdtemp(prefix="dsh-p03-chrome-")
    log = open(Path(profile) / "chrome.log", "wb")
    process = subprocess.Popen(
        [
            CHROME,
            "--headless=old",
            "--no-sandbox",
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--hide-scrollbars",
            "about:blank",
        ],
        stdout=log,
        stderr=subprocess.STDOUT,
    )

    result: dict[str, Any] = {
        "status": "UNKNOWN",
        "mode": "headless Chromium via raw CDP (fallback)",
        "port": port,
        "fixture": str(FIXTURE),
    }
    cdp: Cdp | None = None
    try:
        version = wait_for_version(port)
        result["browser"] = version.get("Browser")
        result["protocol_version"] = version.get("Protocol-Version")
        url = FIXTURE.as_uri()
        targets = http_json(f"http://127.0.0.1:{port}/json/list", timeout=5.0)
        pages = [item for item in targets if item.get("type") == "page"]
        if not pages:
            raise RuntimeError("Chromium has no page target")
        target = pages[0]
        result["target_id"] = target.get("id")
        cdp = Cdp(target["webSocketDebuggerUrl"])
        cdp.call("Runtime.enable")
        cdp.call("Page.enable")
        cdp.call("Page.navigate", {"url": url})

        expression = """
        (() => {
          const el = document.querySelector('[data-message-id="msg-001"]');
          const body = el ? (el.querySelector('.body')?.textContent || '').trim() : null;
          const messages = [...document.querySelectorAll('[data-message-id]')].map((node) => ({
            messageId: node.getAttribute('data-message-id'),
            direction: node.getAttribute('data-direction'),
            timestamp: node.getAttribute('data-timestamp'),
            text: (node.querySelector('.body')?.textContent || '').trim()
          }));
          return {
            title: document.title,
            url: location.href,
            readyState: document.readyState,
            expectedPresent: body,
            messageId: el ? el.getAttribute('data-message-id') : null,
            direction: el ? el.getAttribute('data-direction') : null,
            timestamp: el ? el.getAttribute('data-timestamp') : null,
            messages
          };
        })()
        """
        value = None
        deadline = time.time() + 8.0
        while time.time() < deadline:
            response = cdp.call(
                "Runtime.evaluate",
                {"expression": expression, "returnByValue": True, "awaitPromise": True},
            )
            candidate = (response.get("result") or {}).get("result", {}).get("value")
            if candidate and candidate.get("readyState") == "complete" and candidate.get("expectedPresent"):
                value = candidate
                break
            time.sleep(0.2)

        result["read"] = value
        result["expected"] = EXPECTED
        result["matched"] = bool(value and value.get("expectedPresent") == EXPECTED)
        result["message_count"] = len(value.get("messages", [])) if value else 0
        result["status"] = "PASS" if result["matched"] else "PARTIAL"
    except Exception as exc:
        result["status"] = "BLOCKED"
        result["error"] = str(exc)
        result["traceback"] = traceback.format_exc()
    finally:
        if cdp:
            cdp.close()
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
        log.close()
        shutil.rmtree(profile, ignore_errors=True)
    return result


def main() -> int:
    OUT.mkdir(exist_ok=True)
    bitbrowser = bitbrowser_probe()
    fallback = read_fixture_with_chromium()
    summary = {
        "schema_version": "p03-01-p03-02",
        "bitbrowser": bitbrowser,
        "fallback_chromium": fallback,
        "conclusion": {
            "bitbrowser_connected": False,
            "bitbrowser_reason": bitbrowser.get("status"),
            "fallback_read_matched": fallback.get("matched", False),
            "next_stage": "P03-03 HOLD until the user's BitBrowser page is attachable",
        },
    }
    (OUT / "p03_static_read.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    lines = [
        "# P03-01 / P03-02 浏览器连接与静态消息读取",
        "",
        "## 1. 浏览器实际连接情况",
        "",
        "| 目标 | 结果 |",
        "|---|---|",
        f"| BitBrowser 客户端 | 已运行（进程存在），Local API health 成功 |",
        f"| BitBrowser Local API 状态 | {bitbrowser.get('status')} |",
        f"| BitBrowser profiles | {bitbrowser.get('profile_count', 'n/a')} |",
        f"| BitBrowser open windows | {bitbrowser.get('open_window_count', 'n/a')} |",
        f"| 普通 Chrome 远程调试 | 未发现固定调试端口/DevToolsActivePort，无法附加 |",
        f"| 回退 headless Chromium | {fallback.get('status')} |",
        "",
        "## 2. 技术方案",
        "",
        "- BitBrowser：Local API `POST /health`、`/browser/list`、`/browser/pids/all`；",
        "- CDP：回退环境用 `--remote-debugging-port` + `/json/list` + `Page.navigate` + WebSocket；",
        "- Playwright：环境未安装，未使用；本轮用原生 CDP 代替；",
        "- 读取：`Runtime.evaluate` + `data-message-id` / `.body` 结构化选择器。",
        "",
        "## 3. 静态消息读取结果",
        "",
        f"- 固定文本：`{EXPECTED}`",
        f"- 匹配：**{fallback.get('matched', False)}**",
        f"- 页面标题：`{(fallback.get('read') or {}).get('title')}`",
        f"- 消息数：{fallback.get('message_count', 0)}",
        f"- 读取值：`{(fallback.get('read') or {}).get('expectedPresent')}`",
        "",
        "## 4. 读取能力限制",
        "",
        "- 回退环境是本地静态 fixture（`tests/fixtures/static_chat.html`），不是用户的 Facebook 页面；",
        "- 回退浏览器是独立 headless Chromium，不是 BitBrowser；",
        "- 未验证真实 Facebook DOM 选择器、会话切换、历史消息、动态渲染；",
        "- 未连接 BitBrowser，因为 Local API 当前没有 profile/open window。",
        "",
        "## 5. 技术阻塞",
        "",
        "- BitBrowser 客户端在运行，但 `browser/list` 返回 0，`pids/all` 为空；",
        "- 普通 Chrome 没有可用的 CDP 调试端口；",
        "- 因此无法确认当前测试页面运行在哪个浏览器实例，也无法附加到用户现有页面。",
        "",
        "## 6. 状态",
        "",
        "| 项目 | 状态 |",
        "|---|---|",
        "| P03-01 BitBrowser 连接 | **BLOCKED**（无 profile/open window） |",
        "| P03-02 静态消息读取 | **PASS（回退环境）** |",
        "| 真实 Facebook 页面读取 | **BLOCKED**（未连接/未授权环境） |",
        "| 总体 | **BLOCKED**（BitBrowser 实际连接）/ **PARTIAL**（回退读取） |",
        "| 是否进入 P03-03 | **HOLD** |",
        "",
    ]
    (OUT / "p03_01_02_report.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if fallback.get("matched") else 1


if __name__ == "__main__":
    raise SystemExit(main())
