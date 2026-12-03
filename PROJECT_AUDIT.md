# 消息工作台整体风险审查

> 审查时间：2026-12-02
> 范围：MI 消息接入工作台、控制台、发送链路、诊断/测试数据、与 SR Integration 的连接
> 结论：适合受控本地测试；**不建议以当前状态直接做无人值守生产自动发送**

---

## 一、总体结论

当前系统的发送主链路已经具备：

- 串行发送；
- 发送审核；
- 目标 Thread 校验；
- DOM 发送证据；
- UNKNOWN 不自动重发；
- 失败暂停队列；
- 每小时发送配额。

但仍存在以下高风险点：

```text
1. MI 和 SR 管理接口没有用户级鉴权
2. 测试清理接口可能误删真实数据
3. 人工批量测试与真实业务数据没有服务端隔离标记
4. 风控快照是静态默认值，很多限制没有真正联动
5. 发送配额、随机间隔、队列状态都是全局或内存级
6. 交付同步没有自动对账 worker
7. 会话身份仍有一部分依赖前端合并
```

---

# 二、P0：优先处理的风险

## P0-1 所有 MI 控制接口没有用户鉴权

**位置**

`p05_01_service.py:247` 创建 FastAPI，未注册认证依赖或中间件。

以下接口可直接调用：

```text
POST /api/v1/browser/connect
POST /api/v1/experiment/start
POST /api/v1/experiment/stop
POST /api/v1/manual/messages
POST /api/v1/settings/send-approval
POST /api/v1/diagnostics/clear-test-records
POST /api/v1/replies/{reply_id}/send
```

**影响**

- 本机任意进程可以启动工作流、连接浏览器、写入消息、发送回复；
- 可以关闭发送审核；
- 可以清空测试记录；
- 可以停止服务；
- 如果服务改为监听 `0.0.0.0`，风险会扩大到内网。

**缓解**

- 当前默认监听 `127.0.0.1`，只能部分降低风险；
- 生产前必须有 BFF/登录态、操作者身份和写操作权限；
- 发送、清理、启动、停止必须单独授权；
- 浏览器控制接口不能暴露给普通只读用户。

**优先级：P0。**

---

## P0-2 清理测试记录可能误删真实记录

**位置**

`p05_01_workflow.py:758` `clear_test_records()`

当前识别测试记录的条件：

```text
source in (synthetic, synthetic_batch)
conversation_key like console_lab%
conversation_key like sim-%
conversation_key like dryrun-%
content like TEST-%
```

然后：

```python
DELETE FROM workflow_reply WHERE batch_id IN (...)
DELETE FROM workflow_batch WHERE batch_id IN (...)
DELETE FROM event WHERE event_id IN (...)
```

**风险 1：按内容 `TEST-%` 识别**

真实客户消息正文如果以 `TEST-` 开头，会被当作测试记录删除。

**风险 2：按批次整体删除**

一个批次可能包含：

```text
测试事件 + 真实事件
```

只要其中一个命中测试条件，整个 `workflow_reply` 和 `workflow_batch` 都会被删除，而真实事件仍可能残留在 `event/workflow_event` 中，造成：

- 真实事件指向不存在的 batch；
- 诊断链路断裂；
- 回复和真实消息关系丢失；
- 无法恢复。

**风险 3：没有事务回滚保护**

删除操作没有 `try/except` 回滚；中途失败可能留下部分删除状态。

**建议**

- 禁止按正文前缀识别测试数据；
- 只允许显式 `test_run_id` 或 `source=synthetic*`；
- 删除批次前必须确认整批都是测试数据；
- 先提供 dry-run 预览；
- 管理员权限 + 二次确认；
- 删除前自动备份。

**优先级：P0。**

---

## P0-3 人工批量测试没有服务端测试标记

**位置**

`ManualBatchModal.vue` → `POST /api/v1/manual/messages`

人工批量录入写入的是：

```text
source = manual_assisted
conversation_key = 真实会话
```

与真实人工录入完全一样。

**影响**

- 测试消息会进入真实 SR 会话；
- 可能触发真实 AI 回复；
- 如果发送审核关闭，可能真实发送；
- 后续“清理测试记录”无法可靠识别这些消息；
- 操作者离开页面后，测试消息和真实消息无法区分。

**当前缓解**

- 界面默认勾选“测试期间开启发送审核”；
- 但这只是客户端行为，任何 API 调用方都可以绕过。

**建议**

- 增加服务端 `testRunId` / `dataOrigin=MANUAL_TEST`；
- 测试会话和真实会话分库或分账号；
- 测试批次必须强制 `PENDING_APPROVAL`，不能依靠 UI 勾选；
- 清理接口只按 `testRunId` 删除。

**优先级：P0。**

---

## P0-4 默认 Integration 地址指向 8082 测试实例

**位置**

`p05_01_service.py:223`

```python
os.getenv("P05_INTEGRATION_BASE_URL", "http://127.0.0.1:8082")
```

而 `.env.example` 使用：

```text
P05_INTEGRATION_BASE_URL=http://127.0.0.1:8080
```

**影响**

- 如果启动时没有加载 `.env` 或漏配环境变量，MI 会默认连接 8082 测试 SR；
- 测试/真实环境可能串数据；
- 当前真实联调依赖手工环境变量，配置不够健壮。

**建议**

- 移除测试地址默认值，未配置时启动失败；
- 启动时打印并校验环境；
- 增加 `P05_ENV` 与 SR 环境握手；
- test/prod 使用不同数据库、Token 和浏览器 Profile。

**优先级：P0。**

---

# 三、P1：业务正确性风险

## P1-1 风控快照是静态值

**位置**

`p04_02b_risk_guard.py:17-25` 和
`p05_01_service.py:232`

当前生产入口：

```python
RiskSnapshot(platform_window_known=True)
```

默认值还包括：

```text
account_allowed=True
contact_blocked=False
control_state=NORMAL
circuit_open=False
platform_error=False
outbound_replies_last_hour=0
```

**影响**

- `platform_window_known` 检查被直接跳过；
- `outbound_replies_last_hour` 永远是 0，RiskGuard 的每小时 30 条限制实际不生效；
- SR 会话暂停、联系人拉黑、平台异常没有实时同步；
- 代码里看起来有多层风控，实际有一部分是静态默认值。

**建议**

- 从真实发送记录、SR 会话状态和平台异常状态动态构建快照；
- 将 RiskSnapshot 写入诊断日志，能证明本次判断依据；
- 不能把静态 `platform_window_known=True` 当作真实窗口许可。

**优先级：P1。**

---

## P1-2 发送配额和节奏控制不完整

**位置**

`p05_01_workflow.py:952` 和 `:862-880`

当前：

```text
配额：硬编码 20 条/小时/账号
随机间隔：5-10 秒（仅自动队列）
```

缺口：

- 没有每日上限；
- 固定小时窗口可能在跨小时产生突刺；
- 手动单条发送不经过随机间隔；
- `_next_send_at` 只存在内存，MI 重启后清零；
- 多实例运行时 Jitter 不共享；
- 配额不按环境/Profile 区分；
- 没有按分钟限速或工作时段控制。

**建议**

- 配额配置化，并增加每日上限；
- 发送节流持久化；
- 手动发送也进入统一发送调度器；
- 队列状态按 account/env/profile 隔离；
- 重启后恢复下一次发送时间。

**优先级：P1。**

---

## P1-3 交付同步没有自动对账

当前发送成功后：

```text
SENT_UNVERIFIED
→ confirm SR delivery
```

如果 SR 不可达：

- 回复停留在 `SENT_UNVERIFIED`；
- 只有人工 `reconcile`；
- 没有后台对账 worker；
- 没有重试退避和死信。

**影响**

- 交付记录长期不一致；
- 诊断显示“待确认交付”；
- 操作者可能误以为消息没有发送。

**建议**

- 增加持久化 Delivery Outbox；
- 单 worker 自动重试；
- 同一 attempt 使用幂等键；
- 超过阈值进入 DEAD_LETTER；
- 永远不因交付同步失败而重发。

**优先级：P1。**

---

## P1-4 会话身份仍存在前端合并

**位置**

`console/src/App.vue` 中的 `threadIdFor`、`conversationAliases`、前端合并逻辑。

后端 `workflow_event.conversation_key` 仍可能同时存在：

```text
fb-thread-1139...
fb-thread:1139...
dom:...
```

**影响**

- 同一聊天对象出现多个诊断事件；
- 诊断选择、发送目标、SR 绑定可能不一致；
- 后端没有 canonical thread 唯一约束。

**建议**

- 在 MI 后端落 `conversation_alias` / canonical thread；
- 前端只消费后端 canonical conversation；
- 发送前必须校验 canonical ID；
- 增加冲突报告，不按姓名/内容自动合并。

**优先级：P1。**

---

## P1-5 批量测试入口没有服务端限流

**位置**

`/api/v1/synthetic/messages`、`/api/v1/manual/messages`

批量测试由前端发起多个 HTTP 请求，服务端没有：

- 每 IP/账号速率限制；
- 单批次幂等限制；
- 最大并发保护；
- 队列背压；
- 测试入口权限。

**影响**

- 500 条批量请求可能压垮 SQLite/工作流；
- 同时触发多次 SR/AI 调用；
- 测试流量可能挤占真实业务；
- 任何本地调用者都可以制造压力。

**建议**

- 服务端限制测试批次大小和并发；
- 测试入口单独 API Token；
- 队列有背压和最大待处理数；
- 测试与真实业务使用不同 worker/队列。

**优先级：P1。**

---

## P1-6 发送操作与工作流停止存在竞态

`process_send_queue` 在 engine running 检查和浏览器连接检查之后领取任务；但发送过程中：

- 工作流可能被 stop；
- 浏览器可能断开；
- 发送审核可能被切换。

当前 `send_reply` 会检查 `self.running`，但没有一个覆盖“领取任务到点击发送”的完整租约。

**影响**

- 极端情况下，停止操作后仍可能完成一条已领取的发送；
- 多进程运行时没有 fencing token。

**建议**

- 给发送任务增加 lease/owner/fencing；
- stop 与 send 使用同一状态锁；
- 多实例前不要启用水平扩展。

**优先级：P1。**

---

# 四、P2：健壮性与可维护性风险

## P2-1 SQLite 并发写压力

`p03_03a_store.py:30`

```python
sqlite3.connect(self.path, check_same_thread=False)
PRAGMA journal_mode=WAL
```

但没有设置 `busy_timeout`，大量 batch/HTTP 并发时可能出现：

```text
database is locked
```

**建议**

- 设置 busy_timeout；
- 所有写操作统一事务；
- 高并发发送前不要把 SQLite 当队列数据库；
- 评估迁移到 PostgreSQL/MySQL。

## P2-2 清理操作缺少回滚

`clear_test_records` 多条 DELETE 后统一 commit，但异常时没有 rollback。

**建议**

- 显式事务；
- 失败回滚；
- 清理前自动备份；
- 输出 dry-run 清单。

## P2-3 诊断基线会掩盖历史状态

`diagnostic_state` 是全局单行：

```text
exception_baseline_at
pending_baseline_at
```

影响：

- 所有账号/环境共享基线；
- 旧异常被归入“其他/已归档”，不再进入统计；
- 新操作者可能不知道曾经有未处理异常。

**建议**

- 基线按 account/env 隔离；
- 增加“查看已归档”入口；
- 记录操作者和清理原因。

## P2-4 测试数据清理规则不可审计

当前清理只依赖正文和来源，缺少：

- 操作者；
- 清理原因；
- 清理 ID；
- dry-run 结果；
- 恢复路径。

**建议**

- 生成 `cleanup_run_id`；
- 记录删除数量、条件、操作者、时间；
- 提供备份恢复步骤。

## P2-5 浏览器异常识别有限

当前 `BrowserSender` 能识别：

- 浏览器未连接；
- 输入框不存在；
- 目标 Thread 不匹配；
- 发送按钮不存在；
- outbound 气泡未出现。

但没有专门识别：

- CAPTCHA；
- Checkpoint；
- 账号限制页面；
- 平台警告弹窗；
- 页面语言/布局变化。

**建议**

- 增加页面异常特征检测；
- 一旦命中立即暂停队列；
- 不把验证码页面当作普通发送失败。

## P2-6 SR 管理接口缺少统一鉴权

SR 当前没有 Spring Security，多个管理 Controller 使用：

```text
app.operator-id=${OPERATOR_ID:1}
```

Integration API 有 `X-Integration-Token`，但管理接口不要求用户登录。

**影响**

- 本机任何调用者可读写 SR 管理数据；
- 统一 BFF 尚未建立；
- “谁改了装配”没有审计。

**建议**

- 生产前为 SR 管理 API 增加认证；
- 只允许 BFF 访问；
- 增加 operator/account/env 审计；
- 将 Integration Token 与管理 Session 分离。

**优先级：P1/P0（取决于是否对外暴露）。**

---

# 五、当前做得相对好的部分

- 发送强制串行；
- 发送前校验目标 Thread；
- 输入框非空校验；
- DOM outbound 证据；
- UNKNOWN 不自动重发；
- 失败暂停队列；
- 自动发送和发送审核开关；
- 5-10 秒随机抖动（队列）；
- SR ReplyLimiter / CircuitBreaker / ReplyGuard；
- 诊断链路和 traceId；
- 清理前有数据库备份路径。

---

# 六、建议修复顺序

```text
1. 增加 MI/SR 认证与写操作授权
2. 重做测试数据清理：testRunId + dry-run + 事务 + 备份
3. 服务端强制人工批量测试进入 PENDING_APPROVAL
4. 移除 8082 默认环境回退，启动时校验环境
5. 动态 RiskSnapshot + 可配置每日配额
6. Delivery Outbox + 自动对账
7. 后端 canonical thread + 唯一约束
8. SQLite busy_timeout / 队列背压
9. CAPTCHA/Checkpoint 自动暂停
10. 统一诊断基线的账号/环境作用域
```

---

# 七、上线判断

当前版本适合：

```text
本地测试
受控人工审核
小规模真实会话验证
```

当前版本不适合：

```text
无人值守自动发送
多账号并发
对外暴露 API
长期运行且无人工巡检
```

**结论：不是“完全不可用”，而是“必须有人看着、必须保持审核、必须限制访问范围”。**
