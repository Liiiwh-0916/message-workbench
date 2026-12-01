# 架构与模块职责

## 1. 边界

本项目只负责消息接入与工作流编排，不修改智能回复系统。

- 不 import `backend-java` 源码。
- 不访问智能回复系统数据库。
- 默认 `MockReplyProvider`。
- `HttpReplyProvider` 只通过 HTTP 契约调用，生产默认被 RiskGuard 拦截。
- 真实浏览器只读。

## 2. 核心流程

```text
RawMessage
→ EventStore 标准化/去重
→ IdentityMap
→ RiskGuard
→ ConversationGovernor
→ ReplyProvider
→ WorkflowStore
→ API / 控制台
```

真实观察：

```text
BrowserObserver
→ WorkflowEngine.observe
→ workflow_event = OBSERVED
→ 不进入防抖、RiskGuard 回复路径、Provider、AI、发送
```

## 3. 状态

| 状态 | 含义 |
|---|---|
| `OBSERVED` | 原始观察，只读；不进入回复业务 |
| `BUFFERING` | 防抖等待 |
| `PROCESSING` | Provider 处理中 |
| `GENERATED` | 已生成回复（不代表已发送） |
| `SUPPRESSED` | 拦截/取消 |
| `STALE` | 生成期间被新消息版本淘汰 |
| `UNKNOWN` | 结果未知，禁止盲目重试 |
| `FAILED` | 处理失败 |
| `HANDOFF` | 人工处理，不自动输出 |

交付状态独立于生成状态：`GENERATED` / `CONFIRMED` / `SUPPRESSED` / `UNKNOWN`。

## 4. 时序指标

- `debounce_wait_ms`：首条消息到批次形成的等待。
- `queue_wait_ms`：批次从进入 tick 到开始处理的时间。
- `processing_ms`：Provider + 持久化处理时间。

## 5. 并发

- `WorkflowEngine` 使用 `RLock` 串行化 ingest/observe/tick/stop。
- 同一会话 `ConversationGovernor.generating` 保证单飞。
- `WorkflowScheduler` 是单后台线程、幂等启动。
- 重复提交由 `eventId` / `test_message_key` / `sourceMessageId` 去重。

## 6. 真实浏览器

`BrowserObserver`：

- BitBrowser Local API + CDP
- 指定 `TEST` 环境
- 唯一 Messenger 页面
- 只读 MutationObserver
- 历史基线、稳定窗口、页面刷新重新基线
- 页面关闭 / 安全验证 / 登录页检测

真实页面的 `data-message-id` 写入 `sourceMessageId`，用于同一逻辑消息去重；消息仍标记为低身份可信度，不触发回复。
