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
  "userKey": "console_operator"
}
```

返回 `eventId`、状态、是否重复、是否缓冲。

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

数据来源：`synthetic`（合成） / `bitbrowser_dom`（真实只读观察）
