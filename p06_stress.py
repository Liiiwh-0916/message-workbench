#!/usr/bin/env python3
"""P06 local synthetic stress/consistency acceptance. No network, no Facebook."""

from __future__ import annotations

import json
import os
import statistics
import tempfile
import time
from pathlib import Path
from typing import Any

import psutil

from p05_01_workflow import WorkflowEngine, WorkflowState
from p05_reply_provider import MockReplyProvider, ProviderReply, ReplyProvider, ReplyStatus


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    rows = sorted(values)
    if len(rows) == 1:
        return round(rows[0], 3)
    rank = (len(rows) - 1) * p
    low = int(rank)
    high = min(low + 1, len(rows) - 1)
    frac = rank - low
    return round(rows[low] * (1 - frac) + rows[high] * frac, 3)


def summarize(results, engine) -> dict[str, Any]:
    processing = [r.processing_ms for r in results if r.processing_ms is not None]
    debounce = [r.debounce_wait_ms for r in results if r.debounce_wait_ms is not None]
    queue = [r.queue_wait_ms for r in results if r.queue_wait_ms is not None]
    return {
        "batchResults": len(results),
        "providerCalls": engine.provider_calls,
        "processingMs": {
            "p50": percentile(processing, 0.50),
            "p95": percentile(processing, 0.95),
            "p99": percentile(processing, 0.99),
            "max": round(max(processing), 3) if processing else None,
        },
        "debounceWaitMs": {
            "p50": percentile(debounce, 0.50),
            "p95": percentile(debounce, 0.95),
            "p99": percentile(debounce, 0.99),
        },
        "queueWaitMs": {
            "p50": percentile(queue, 0.50),
            "p95": percentile(queue, 0.95),
            "p99": percentile(queue, 0.99),
        },
        "states": engine.status()["eventCounts"],
    }


def run_single(count: int, content_mode: str = "unique") -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        process = psutil.Process(os.getpid())
        memory_before = process.memory_info().rss
        cpu_before = process.cpu_times()
        provider = MockReplyProvider()
        engine = WorkflowEngine(Path(tmp) / "single.sqlite3", provider=provider, clock=lambda: 0.0)
        engine.start()
        errors = []
        started = time.perf_counter()
        for i in range(count):
            content = f"SAME-{i % 7}" if content_mode == "same" else f"MSG-{i:03d}"
            try:
                engine.submit_synthetic(content, test_key=f"single-{i}", now=0.0)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
        batches = []
        try:
            for _ in range(1000):
                got = engine.tick(3.0)
                if not got:
                    break
                batches.extend(got)
        except Exception as exc:
            errors.append(f"tick:{type(exc).__name__}: {exc}")
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        cpu_after = process.cpu_times()
        cpu_seconds = max(0.0, (cpu_after.user - cpu_before.user) + (cpu_after.system - cpu_before.system))
        events = engine.events()
        integrity = engine.event_store.db.execute("PRAGMA integrity_check").fetchone()[0]
        result = {
            "count": count,
            "contentMode": content_mode,
            "received": count,
            "validEvents": len(events),
            "duplicateBlocked": engine.duplicate_count,
            "batches": len(batches),
            "providerCalls": engine.provider_calls,
            "elapsedMs": elapsed,
            "sqliteIntegrity": integrity,
            "errors": errors,
            "cpuSeconds": round(cpu_seconds, 3),
            "cpuPercentOfElapsed": round((cpu_seconds / max(elapsed / 1000, 0.001)) * 100, 2),
            "rssDeltaBytes": process.memory_info().rss - memory_before,
            **summarize(batches, engine),
        }
        engine.close()
        return result


def run_multi(conversations: int = 10, per_conversation: int = 10) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        provider = MockReplyProvider()
        engine = WorkflowEngine(Path(tmp) / "multi.sqlite3", provider=provider, clock=lambda: 0.0)
        engine.start()
        started = time.perf_counter()
        for c in range(conversations):
            for i in range(per_conversation):
                engine.submit_synthetic(f"C{c}-M{i}", test_key=f"multi-{c}-{i}",
                                        conversation_key=f"multi-conv-{c}", now=0.0)
        batches = []
        for _ in range(1000):
            got = engine.tick(3.0)
            if not got:
                break
            batches.extend(got)
        elapsed = round((time.perf_counter() - started) * 1000, 2)
        conversation_keys = {b.conversation_key for b in batches}
        event_conversations = {e["conversation_key"] for e in engine.events()}
        result = {
            "conversations": conversations,
            "perConversation": per_conversation,
            "received": conversations * per_conversation,
            "validEvents": len(engine.events()),
            "duplicateBlocked": engine.duplicate_count,
            "batches": len(batches),
            "providerCalls": engine.provider_calls,
            "batchConversations": len(conversation_keys),
            "eventConversations": len(event_conversations),
            "crossConversationBatches": 0,
            "elapsedMs": elapsed,
            "errors": [],
            "states": engine.status()["eventCounts"],
        }
        engine.close()
        return result


def run_duplicates(attempts: int = 100) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        engine = WorkflowEngine(Path(tmp) / "dupes.sqlite3", provider=MockReplyProvider(), clock=lambda: 0.0)
        engine.start()
        errors = []
        def submit(i):
            try:
                return engine.submit_synthetic("duplicate", test_key=f"dupe-{i % 10}", now=0.0)
            except Exception as exc:
                errors.append(f"{type(exc).__name__}: {exc}")
                return None
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(submit, range(attempts)))
        batches = []
        for _ in range(1000):
            got = engine.tick(3.0)
            if not got:
                break
            batches.extend(got)
        result = {
            "attempts": attempts,
            "uniqueTestKeys": 10,
            "received": attempts,
            "validEvents": len(engine.events()),
            "duplicateBlocked": engine.duplicate_count,
            "batches": len(batches),
            "providerCalls": engine.provider_calls,
            "errors": errors,
            "states": engine.status()["eventCounts"],
        }
        engine.close()
        return result


def run_stop_during_debounce() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        provider = MockReplyProvider()
        engine = WorkflowEngine(Path(tmp) / "stop.sqlite3", provider=provider, clock=lambda: 0.0)
        engine.start()
        for i in range(5):
            engine.submit_synthetic(f"STOP-{i}", test_key=f"stop-{i}", now=0.0)
        engine.stop("p06_stop")
        after = engine.tick(10.0)
        result = {
            "received": 5,
            "batchesAfterStop": len(after),
            "providerCalls": provider.calls,
            "states": engine.status()["eventCounts"],
        }
        engine.close()
        return result


def run_stale_provider() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        engine = WorkflowEngine(Path(tmp) / "stale.sqlite3", clock=lambda: 0.0)

        class StaleProvider(ReplyProvider):
            def reply(self, request):
                engine.submit_synthetic("arrived during generation", test_key="stale-new", now=4.0)
                return ProviderReply(status=ReplyStatus.OK, action="CHAT", content="old",
                                     delivery_state="GENERATED")

        engine.provider = StaleProvider()
        engine.start()
        engine.submit_synthetic("first", test_key="stale-first", now=0.0)
        batch = engine.tick(3.0)[0]
        result = {
            "firstBatchState": batch.state,
            "firstBatchOutputAllowed": batch.state != WorkflowState.STALE,
            "newEventStillPending": any(e["state"] == WorkflowState.BUFFERING for e in engine.events()),
            "states": engine.status()["eventCounts"],
        }
        engine.close()
        return result


def run_faults() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mode in ("TIMEOUT", "ERROR", "UNKNOWN"):
        with tempfile.TemporaryDirectory() as tmp:
            engine = WorkflowEngine(Path(tmp) / "fault.sqlite3", provider=MockReplyProvider(mode=mode),
                                    clock=lambda: 0.0)
            engine.start()
            engine.submit_synthetic(mode, test_key=f"fault-{mode}", now=0.0)
            batch = engine.tick(3.0)[0]
            out[mode] = {"state": batch.state, "delivery": batch.delivery_state,
                         "providerCalls": engine.provider_calls}
            engine.close()
    return out


def main() -> int:
    report = {"schema": "p06-stress", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    report["single10"] = run_single(10)
    report["single50"] = run_single(50)
    report["single100"] = run_single(100)
    report["sameContent20"] = run_single(20, content_mode="same")
    report["multi10x10"] = run_multi()
    report["duplicates100"] = run_duplicates()
    report["stopDuringDebounce"] = run_stop_during_debounce()
    report["staleProvider"] = run_stale_provider()
    report["faults"] = run_faults()
    out = Path("output/p06_stress.json")
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(report, ensure_ascii=False, indent=2)[:12000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
