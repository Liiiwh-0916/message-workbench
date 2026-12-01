# SQLite 说明

默认路径：`runtime/p05_workflow.sqlite3`  
可通过 `P05_DB_PATH` 覆盖。

本项目 SQLite 只属于消息接入系统，**不与智能回复系统共享**。

## 表

### `event`

原始/标准化事件与 JSON：

- `event_key`：来源去重键
- `event_id`
- `client_message_id`
- `event_json`
- `state` / `uncertain`

### `identity`

人工确认的账号/会话/用户映射：

- `kind`
- `account_key`
- `external_key`
- `internal_id`
- `confirmed`

### `gov_pending`

防抖待处理事件；`seq` 保序。

### `gov_batch`

批次：

- `batch_id`
- `event_ids_json`
- `content`
- `state`
- `result_json`

### `workflow_event`

工作流事件：

- `event_id` → `batch_id` / `reply_id`
- `state`
- `delivery_state`
- `reason`
- `manual_required`

### `workflow_batch`

- `batch_id`
- `event_ids_json`
- `content`
- `state` / `delivery_state`
- `provider_status` / `action` / `trace_id`
- `latency_ms` / `reason`

### `workflow_reply`

- `reply_id`
- `batch_id`
- `event_ids_json`
- `content` / `action` / `status` / `delivery_state`

### `workflow_risk`

RiskGuard 实际判定记录：`allowed`、`reason`、`requires_manual`。

## 一致性

- 一个事件只进入一个批次（`gov_batch.event_ids_json` 并集应覆盖全部业务事件）。
- `batch.content` 必须与 `event_ids` 顺序一致的正文拼接。
- 同一 `event_id` 不重复处理。
- 同一 `client_message_id` 不重复生成。
- `workflow_reply.batch_id` 必须对应已有批次。
- 不同会话的批次不混合。

## 备份与清理

运行数据在 `runtime/`，不属于源码。  
清理前先 `./stop.sh`，再备份/删除 SQLite。  
不要删除智能回复系统的数据库。
