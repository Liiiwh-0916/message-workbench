# P08 自动发送首版实现记录

## 状态

- BrowserSender：已实现
- 发送意图：复用 `workflow_reply`，未新建 outbox 表
- SR 交付：复用现有 `/delivery`
- 控制台：已接「自动发送当前回复」
- 实际平台发送：**已执行一次**（测试对象 مروان）
- 发送结果：`SENT_UNVERIFIED`，SR `CONFIRMED`（BROWSER_DOM_RECONCILED）

## 复用关系

```text
现有 reply row       -> 发送意图记录
现有 workflow_reply  -> client_send_id / send_status / evidence
现有 SR /delivery    -> 浏览器气泡验证后更新
现有 Integration API -> 不新增 SR 接口
现有 BrowserObserver -> CDP session
```

## 新增代码

- `p07_05_browser_sender.py`
  - 校验当前 conversationKey；
  - 校验输入框为空；
  - CDP 填入文本；
  - 点击发送按钮；
  - 精确匹配 outbound 气泡；
  - 返回 SENT_UNVERIFIED / UNKNOWN / FAILED / DRY_RUN。
- `p05_01_workflow.py`
  - `workflow_reply` 增加 client_send_id、send_status、evidence、sent_at；
  - `WorkflowStore.begin_send/finish_send/get_reply`；
  - `WorkflowEngine.send_reply()`。
- `p05_01_service.py`
  - `POST /api/v1/replies/{reply_id}/send`
  - `P05_AUTO_SEND_ENABLED` 开关。
- 控制台
  - 下一步卡片改为「自动发送到当前聊天」；
  - 发送状态显示。

## Dry-run 结果

```json
{
  "replyId": "reply_batch_4f358467b5b842b6b167b38dcaa3e390",
  "send": {
    "status": "DRY_RUN",
    "threadId": "2215240302421417",
    "conversationKey": "dom:2c057fd193100a309e27177d",
    "cleared": true
  },
  "deliveryState": "GENERATED"
}
```

输入框已清空，没有发送任何消息。

## 尚未完成

- `DeliveryGate` 发送前复核已接入（账号/停联/暂停/版本/配额）；
- `PlatformSendQuota` 已接入；
- 进程重启时 PENDING_SEND/SENDING 自动转 UNKNOWN，不重发；
- 真实发送已执行一次，页面气泡对账后 CONFIRMED；
- 多会话发送队列未做。

## 下一步

先人工授权发送一条测试回复，验证：

1. 只发一次；
2. 目标 thread 正确；
3. 页面出现 outbound 气泡；
4. 现有 SR `/delivery` 收到 `CONFIRMED`；
5. 失败/未知不重试。

---

## 10. 首次真实发送记录

12:33 对 `reply_batch_4f358467b5b842b6b167b38dcaa3e390` 执行真实发送：

```text
target thread: 2215240302421417
content: 这是在测我回不回消息吗
outbound messageId: 100062636456802@msgr.7531575775301062838
```

第一次发送器在 1.2 秒内读取页面，未看到气泡，返回 `UNKNOWN`。
随后页面出现 outbound 气泡，按原 messageId 对账：

```text
send_status: SENT_UNVERIFIED
delivery_state: CONFIRMED
reason: BROWSER_DOM_RECONCILED
```

没有第二次点击发送；没有重复消息。
发送器已改为点击后轮询页面，并支持中文冒号 `你：` 的 outbound 识别。

---

## 11. 串行发送队列（后续）

- `workflow_reply.send_status=QUEUED` 复用为队列记录；
- `POST /api/v1/replies/{reply_id}/queue` 入队；
- `WorkflowScheduler` 每个 tick 最多处理一条；
- `target_thread_id` 支持切换目标会话；
- FAILED/UNKNOWN/交付未确认时暂停整个队列；
- `POST /api/v1/send-queue/resume` 人工恢复；
- 控制台显示队列暂停原因、待发送数量和恢复按钮。

本地验证：

- `test_serial_queue_sends_one_reply`
- `test_unknown_pauses_queue_and_resume_continues_next`
- `test_navigates_to_target_thread_before_send`

仍未做真实双会话自动发送现场验收。
