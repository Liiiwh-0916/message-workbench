# 消息接入系统 ↔ 智能回复系统 集成契约

版本：`1.0-draft`  
状态：**P07-01 已在 backend-java 实现；待 P07-02 HTTP 双系统联调**  
适用：P07 双系统接口集成

## 1. 系统边界

```text
Facebook / BitBrowser（获准只读）
        ↓
消息接入系统（MI）
  来源读取、标准化、去重、防抖、身份映射、交付状态
        ↓ HTTP
智能回复系统（SR）
  用户、业务会话、记忆、粉丝状态、回复决策、模型生成
```

- MI 不管理用户资料、长期记忆、粉丝状态或回复策略。
- SR 不直接读取浏览器 DOM，也不共享 MI 的 SQLite。
- 真实平台发送，只有 MI 在获得授权并完成交付确认后才能标记 `CONFIRMED`。
- 当前 MI 默认 `MockReplyProvider`；SR 未修改。

## 2. 多会话范围

一个 Facebook 运营账号可以对应多个聊天对象。

| 标识 | 所属 | 说明 |
|---|---|---|
| `accountKey` | MI | 运营账号别名，不泄露登录信息 |
| `threadKey` | MI | 聊天线程本地键；不直接作为内部 userId |
| `externalUserId` | MI→SR | 平台外部用户标识；未确认时不得自动绑定 |
| `userId` | SR | 智能回复系统内部用户 |
| `conversationId` | SR | 智能回复系统业务会话 |
| `clientRequestId` | MI | 一次逻辑提交的幂等键，重试必须复用 |
| `eventId` | MI | 原始消息事件 ID；批次内保序 |
| `batchId` | MI | 防抖聚合批次 ID |
| `userMessageId` | SR | SR 的用户消息 ID |
| `assistantMessageId` | SR | SR 的助手消息 ID |
| `traceId` | SR | 服务端链路 ID |

### 当前收件箱能力

**当前没有真正的收件箱级实时来源接口。**

- `BrowserObserver` 只能观察当前打开的指定 Messenger 页面；
- 不能在多个聊天线程之间自动切换/监听；
- 本地 `WorkflowEngine` 已支持按 `accountKey + conversationKey` 独立路由、防抖和并发控制；
- 真实收件箱发现需要新的平台授权来源适配器，属于后续独立验收，不在本契约内假装已具备。

多会话路由已用本地夹具/合成数据验证，见 `output/p06_03_contract_report.md`。

## 3. 现有接口

### 3.1 现有 Spring Boot 消息接口

```text
POST /api/v1/conversations/{conversationId}/messages?userId={userId}
```

请求：

```json
{
  "clientMsgId": "...",
  "content": "...",
  "retry": false,
  "polish": false
}
```

特点：

- 同步返回；
- 单 `content`，无原生 messages[] 批量输入；
- assistant 以 `COMPLETED` 落库；
- 没有 `delivery_state`；
- 没有按 `clientMsgId` 查询的公开接口；
- 不能安全表达 `GENERATED` / `CONFIRMED` / `SUPPRESSED` / `UNKNOWN`。

**结论：现有接口可用于 DIRECT/本地兼容，不足以承载 EXTERNAL 正式集成。**

## 4. 正式集成接口（需要 SR 新增）

下列接口为 P07 正式契约，P07-01 已在 `backend-java` 实现并通过 MockMvc 验收；尚未与 MI 真实 HTTP 联调。

### 4.1 健康检查

```text
GET /api/v1/integration/health
```

```json
{
  "status": "ok",
  "service": "smart-reply",
  "version": "1.0",
  "time": "2026-11-25T08:00:00Z"
}
```

### 4.2 外部身份绑定

```text
POST /api/v1/integration/identity-bindings
```

请求：

```json
{
  "accountKey": "fb_account_a",
  "externalUserId": "external_123",
  "displayName": "可选",
  "clientBindingId": "bind-001",
  "metadata": {"source": "messenger"}
}
```

响应：

```json
{
  "bindingId": "bind_...",
  "externalUserId": "external_123",
  "userId": "1001",
  "confidence": "CONFIRMED",
  "created": true,
  "traceId": "trace_..."
}
```

规则：

- 绑定必须由 SR 的用户管理模块完成；
- MI 不自动创建用户；
- `clientBindingId` 幂等；
- 未确认身份不能进入回复业务。

### 4.3 消息提交与回复生成

```text
POST /api/v1/integration/messages
```

请求：

```json
{
  "accountKey": "fb_account_a",
  "threadKey": "thread_hash_a",
  "externalUserId": "external_123",
  "clientRequestId": "cmid_batch_...",
  "batchId": "batch_...",
  "eventIds": ["evt_1", "evt_2", "evt_3"],
  "content": "第一条\n第二条\n第三条",
  "occurredAt": "2026-11-25T08:00:00Z",
  "deliveryMode": "EXTERNAL",
  "sourceMessageId": null,
  "metadata": {"source": "synthetic", "orderPreserved": true}
}
```

响应：

```json
{
  "traceId": "trace_...",
  "clientRequestId": "cmid_batch_...",
  "userId": "1001",
  "conversationId": "2001",
  "userMessageId": "9001",
  "assistantMessageId": "9002",
  "action": "CHAT",
  "content": "回复文本",
  "generationStatus": "COMPLETED",
  "deliveryState": "GENERATED",
  "retryable": false,
  "latencyMs": 812
}
```

规则：

- `clientRequestId` 是幂等键；同一请求重试返回同一 `userMessageId` / `assistantMessageId`；
- `deliveryMode=EXTERNAL` 时，assistant 返回 `GENERATED`，不是 `CONFIRMED`；
- SR 必须在历史查询中排除未确认的 assistant；
- 原 `eventIds` 顺序必须被 SR 记录或原样回显，供 MI 对账；
- `content` 是 MI 聚合后的单次用户表达；SR 不得把它当作多条独立消息改写；
- `HANDOFF` 不得作为普通自动回复返回给外部发送。

### 4.4 按幂等键查询

```text
GET /api/v1/integration/messages/by-client-request-id/{clientRequestId}
```

返回与 4.3 相同结构；不存在返回 `404 NOT_FOUND`。

用途：

- 超时后查询原请求是否已处理；
- 重启后对账；
- 不生成新 `clientRequestId`。

### 4.5 交付状态确认

```text
POST /api/v1/integration/messages/{assistantMessageId}/delivery
```

请求：

```json
{
  "deliveryState": "CONFIRMED",
  "reason": "platform_send_confirmed",
  "generationAttempt": 1,
  "userId": "1001",
  "conversationId": "2001"
}
```

响应：

```json
{
  "assistantMessageId": "9002",
  "deliveryState": "CONFIRMED",
  "deliveredAt": "2026-11-25T08:00:02Z",
  "reason": "platform_send_confirmed"
}
```

规则：

- 必须校验 userId、conversationId、assistantMessageId 归属；
- 幂等：重复 `CONFIRMED` 返回成功；
- 使用原子条件更新；
- 只允许 `GENERATED → CONFIRMED/SUPPRESSED/UNKNOWN`、`UNKNOWN → CONFIRMED/SUPPRESSED`；
- 禁止回退；
- `generationAttempt` 防止旧任务修改新任务；
- `deliveryState=CONFIRMED` 之前，assistant 不得进入有效历史；
- `userId` / `conversationId` 为可选的归属校验字段；提供时必须与 assistant 所属用户/会话一致。调用方 token 仍是第一道权限。
- 查询和交付接口支持可选 `X-Account-Key` 头；提供时必须与请求所属账号一致。

## 5. 动作语义

| action | 语义 | 自动输出 | 交付要求 |
|---|---|---|---|
| `CHAT` | 普通对话回复 | 是 | 外部发送成功后 `CONFIRMED` |
| `ANSWER` | 知识/事实回答 | 是 | 同上 |
| `INVITE` | 邀请动作，受渠道/授权约束 | 条件允许 | 必须确认权限；否则 `SUPPRESSED` |
| `END` | 结束会话，后续不再自动回复 | 仅最终消息 | 确认后标记 `CONFIRMED` |
| `HANDOFF` | 转人工，停止自动回复 | **否** | `manual_required=true`，不自动发送 |
| `SILENT` | 不回复，保留用户消息 | **否** | `SUPPRESSED` |
| `REFUSE` | 明确拒绝，不再推进 | **默认否** | `SUPPRESSED`，需要时可人工复核 |
| `STOP` | 用户要求停止联系 | **否** | `SUPPRESSED`，并设置 contact blocked |

补充：

- `SILENT` 不产生 assistant 内容；
- `REFUSE` 与 `SILENT` 的区别是前者有明确拒绝语义，但默认同样不自动发送；
- `STOP` 是最高优先级停联信号，必须取消待执行和抑制在途回复；
- `HANDOFF` 只能进入人工队列，不能当作普通回复。

## 6. 交付状态

| 状态 | 含义 | 历史 |
|---|---|---|
| `GENERATED` | 已生成，未确认发送 | 不进入有效历史 |
| `CONFIRMED` | 已确认外部发送成功 | 进入有效历史 |
| `SUPPRESSED` | 明确取消/禁止发送 | 不进入有效历史 |
| `UNKNOWN` | 发送/处理结果未知 | 暂停，人工对账 |

`GENERATED`、`SUPPRESSED`、`UNKNOWN` 都不能被当成 `CONFIRMED`。

## 7. 超时、异常与幂等

| 情况 | 处理 |
|---|---|
| 生成超时 | 不换新 `clientRequestId`；查询 4.4 |
| 查询到 COMPLETED | 复用原结果 |
| 查询到 PENDING | 等待，不重试 |
| 查询到 FAILED | 仅对可重试错误用原幂等键重试 |
| 查询 404 | 确认查询可靠后，用原幂等键重提 |
| 交付 UNKNOWN | 暂停发送，单独对账，不盲目重发 |
| 409 幂等冲突 | 不覆盖，转人工/报错 |
| 503/504 | 记录 trace，按原幂等键对账 |

## 8. 现有接口需要 SR 调整的部分

1. 增加 `delivery_state`、`delivery_reason`、`delivered_at`。
2. 历史/摘要/`lastAssistantAction` / 限流查询只使用 `CONFIRMED` assistant。
3. 增加按 `clientRequestId` 查询接口。
4. 增加交付状态确认接口。
5. `EXTERNAL` 模式下 assistant 不得先以 COMPLETED 进入有效历史。
6. `contactBlocked` 在调用模型前直接短路。
7. `SILENT` / `REFUSE` / `STOP` / `HANDOFF` 的语义与返回 action 对齐。
8. 明确模型调用限额与平台发送限额分离。

这些调整属于 SR 独立改造需求，见 `智能回复系统接口适配需求.md`，本消息接入项目不修改 `backend-java`。

## 9. 集成门禁

在 P07 双方验收前，以下不得标记为通过：

- 真实独立入站；
- EXTERNAL 回复的 `GENERATED → CONFIRMED`；
- 未确认回复不进入历史；
- UNKNOWN 对账；
- 多会话真实收件箱接入；
- 平台发送权限与限流。
