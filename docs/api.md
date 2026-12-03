# API 接口

Base URL：`http://127.0.0.1:8101/api/v1`

## 运行状态

### `GET /health`

```json
{"status":"ok"}
```

### `GET /status`

返回：

- `running`
- `provider` / `providerMode` / `mockMode`
- `providerCalls` / `duplicateCount`
- `config`：静默、最大等待、单批上限
- `pending`
- `sendJitterMinSeconds` / `sendJitterMaxSeconds` / `nextSendInSeconds`
- `eventCounts` / `batchCounts` / `replyCount`
- `riskSnapshot`
- `scheduler`

### `GET /browser/status`

真实浏览器观察状态：

```json
{
  "connected": true,
  "observerRunning": true,
  "profile": "TEST",
  "pageTitle": "Messenger | Facebook",
  "pagePathTemplate": "/messages/e2ee/t/{thread_id}",
  "baselineCount": 15,
  "observedCount": 0,
  "settleUncertainCount": 0,
  "lastObservedAt": null,
  "pausedReason": null,
  "error": null,
  "dataSource": "OBSERVED"
}
```

### 浏览器控制

- `POST /browser/connect`
- `POST /browser/disconnect`，body 可选 `{"reason":"..."}`

## 实验控制

- `POST /experiment/start`
- `POST /experiment/stop`，body 可选 `{"reason":"..."}`
- `POST /engine/tick`，body 可选 `{"now": 3.0}`
- `POST /provider/mock-mode`，body `{"mode":"NORMAL"}`  
  模式：`NORMAL` / `SILENT` / `REFUSED` / `STOPPED` / `HANDOFF` / `TIMEOUT` / `ERROR` / `UNKNOWN`

## 合成消息

`POST /synthetic/messages`

```json
{
  "content": "测试消息",
  "testKey": "idempotency-key",
  "conversationKey": "console_lab",
  "userKey": "console_operator",
  "batchMode": false
}
```

返回 `eventId`、状态、是否重复、是否缓冲。

批量并发测试时传 `batchMode: true`：

```json
{
  "content": "并发测试 #1",
  "testKey": "batch-run-1",
  "conversationKey": "console_lab/batch-run/0",
  "userKey": "console_operator/0",
  "batchMode": true
}
```

`batchMode: true` 的事件：

- 来源为 `synthetic_batch`；
- 仅在测试会话中可见，不进入真实业务收件箱；
- 不进入自动发送队列；
- 并发写入时由多个 HTTP 请求共同构成压力，工作流内部仍按批次异步处理。

## 诊断基线

- `POST /diagnostics/clear-exceptions`：把当前异常归档，之后新异常继续记录
- `POST /diagnostics/clear-pending`：把当前待处理归档，之后新待处理继续记录
- `POST /diagnostics/clear-test-records`：删除 synthetic、console_lab、sim-/dryrun- 和 TEST- 测试记录，保留真实会话

归档只影响诊断展示和统计，不删除事件或发送证据。

## 发送队列进度

### `GET /send-queue/items`

返回当前发送中、排队中、待审核、待确认/异常的队列条目和计数：

```json
{
  "current": null,
  "items": [],
  "counts": {
    "queued": 0,
    "sending": 0,
    "pendingApproval": 0,
    "sentUnverified": 0,
    "unknown": 0,
    "failed": 0
  },
  "nextSendInSeconds": 0,
  "jitter": {"minSeconds": 5, "maxSeconds": 10}
}
```

前端顶部「队列」入口会打开只读进度抽屉。阶段显示来自真实 `send_status`，不伪造百分比或 ETA。

## 查询

- `GET /events?state=&conversationKey=&limit=`
- `GET /events/{event_id}`
- `GET /batches?limit=`
- `GET /batches/{batch_id}`
- `GET /replies?limit=`
- `GET /replies/{reply_id}`
- `GET /risk-records?limit=`
- `GET /logs?limit=`

事件包含正文、方向、`sourceMessageId`、`clientMessageId`、状态、交付状态、批次/回复关联。

## 枚举

生成状态：`OBSERVED` / `BUFFERING` / `PROCESSING` / `GENERATED` / `SUPPRESSED` / `STALE` / `UNKNOWN` / `FAILED` / `HANDOFF`

交付状态：`GENERATED` / `CONFIRMED` / `SUPPRESSED` / `UNKNOWN`

数据来源：`synthetic`（单条合成） / `synthetic_batch`（批量合成） / `bitbrowser_dom`（真实只读观察）
