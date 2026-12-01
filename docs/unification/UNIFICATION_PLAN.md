# 智能对话平台与消息接入工作台：解耦合并实施规划

> 状态：可行性方案，待审核
> 原则：产品层合并，服务层解耦，数据层不共享

---

## 1. 目标与非目标

### 目标

1. 一个统一前端入口，统一导航、登录态和设计系统。
2. SR 与 MI 仍作为两个独立后端部署，可独立重启、扩缩容和回滚。
3. 两侧通过版本化 API / BFF 协作，不在浏览器暴露内部 Token。
4. 会话身份、发送状态、环境隔离、鉴权有明确契约。
5. 保留现有收件箱、发送审核、队列、诊断、装配和翻译能力。

### 非目标

- 不合并 SR 与 MI 的数据库。
- 不让 MI 读取 SR 的业务表。
- 不把 AI 生成迁入 MI。
- 不让 SR 直接控制浏览器。
- 不在迁移期间做 SR/MI 双写。
- 不为了统一 UI 伪造状态或合并无法证明的会话。

---

## 2. 目标架构

```text
Unified Web (single frontend)
   /inbox
   /diagnostics
   /setup
   /platform
        |
        v
BFF / Gateway
   - session / operator / account / env
   - /api/mi/*  -> MI 8101
   - /api/sr/*  -> SR 8080
   - /api/bff/* aggregation + cache
        |
   +----+-------------------+
   |                        |
   v                        v
SR backend (8080)       MI backend (8101)
MySQL                    SQLite
AI / Persona            Browser / Observation
Business / Conversation  Queue / Delivery
Translation cache        Workbench / Diagnostics
```

### 推荐决策

- BFF 优先做成独立薄服务。
- 人力不足时，M2/M3 阶段可先由 MI 后端提供 `/bff` 模块，但必须与 MI 领域路由隔离，并保留后续提取计划。
- 前端使用一个 Vite 应用，以现有工作台 `console` 为壳，增加 `/platform` 路由；不使用 iframe。

---

## 3. 领域边界

| 领域 | 所有者 | 说明 |
|---|---|---|
| Persona / Business / Channel | SR | 业务事实和边界 |
| User / Conversation / Message | SR | 业务会话与生成记录 |
| AI 回复生成、交付语义 | SR | MI 只消费 Integration API |
| Browser Observation | MI | 页面采集、基线、会话切换 |
| Thread Alias / Canonical Identity | MI | 外部渠道身份 |
| Send Queue / Browser Send / Evidence | MI | 发送操作事实 |
| Workbench Inbox / Diagnostics | MI | 操作界面 |
| 翻译 | SR | 复用 TranslateClient 和 zh_reference 缓存 |
| Integration Profile | SR | 账号级装配 |
| 登录 / 会话 / 环境 | BFF | 统一入口 |

---

## 4. 里程碑总览

```text
M0  契约盘点与冻结
M1  登录、Operator、Account、Env
M4  BFF 骨架（可与 M2/M3 并行）
M2  Canonical ThreadId + Alias
M3  Send Outbox + 交付对账
M5  统一前端 Shell
M6  页面迁移
M7  灰度切换与旧入口下线
```

依赖关系：

```text
M0 → M1 → M2 → M3 → M5 → M6 → M7
          ↘ M4 ↗
```

> M4 可以先做认证和路由骨架，聚合接口在 M2/M3 数据稳定后补齐。

---

## 5. 分阶段实施

### M0：契约盘点与冻结

**任务**

- 列出 SR Integration API 和 MI BFF 候选 API。
- 列出所有状态枚举：event、batch、reply、send、delivery、risk。
- 绘制消息流转图：MI event → SR conversation/message → AI → delivery → workbench。
- 列出所有直接访问 SR 管理接口的前端调用。
- 列出所有使用内部 Token 的位置。
- 确定 env / accountKey / operatorId 的唯一定义。
- 确定历史 MI 测试数据是否迁移。

**交付物**

- `API_INVENTORY.md`
- `STATE_MACHINE.md`
- `DATA_OWNERSHIP.md`
- 迁移范围和回滚点说明

**退出条件**

- 所有跨服务字段有唯一名称和语义。
- 没有“两边都主写”的字段。
- M1 的鉴权模型获得确认。

---

### M1：登录、Operator、Account、Env

**任务**

- 建立 BFF 登录和 session cookie。
- 统一上下文：

```text
operatorId
accountKey
env (local/test/prod)
roles
```

- SR/MI 服务到服务 Token 带上下文。
- BFF 根据服务端 session 决定 env，不信任前端传入。
- 前端显示环境标识，测试环境不能连接生产浏览器 profile。
- 所有业务接口禁止匿名访问。
- 写操作记录审计日志。

**表/存储**

- 用户和 session 可以复用 SR operator 体系。
- 不把 SR 密码或 Integration Token 暴露给浏览器。

**测试**

- 未登录 → 401/跳转登录。
- 账号 A 不能读取账号 B 会话。
- test 环境不能访问 prod 数据。
- 浏览器源码中不存在内部 Token。

**退出条件**

- 所有入口只有一个登录态。
- 服务端能可靠确定 operator/account/env。

---

### M4：BFF 骨架

**任务**

- 固定路由：

```text
/api/bff/session
/api/bff/snapshot
/api/sr/*
/api/mi/*
```

- 统一错误格式和 traceId。
- 聚合工作台首屏数据，减少当前 7 个并发请求。
- 增加 ETag / version，支持 304。
- 失败时返回“部分数据”标记，不伪造完整快照。
- 缓存只做短 TTL，不缓存写操作结果。

**交付物**

- BFF 服务骨架
- 路由和鉴权中间件
- 首屏 snapshot API
- 契约测试

**退出条件**

- 前端只通过 BFF 访问后端。
- 页面刷新只发一个首屏快照请求。
- 旧响应不会覆盖新响应。

---

### M2：Canonical ThreadId + Alias

**问题**

当前存在：

```text
fb-thread-1139321938682572
fb-thread:1139321938682572
dom:21011c90e0f588c61e0a71da
```

前端合并只能解决展示，不能解决发送身份和 SR 会话绑定。

**任务**

1. MI 增加别名表：

```text
conversation_alias
- id
- account_key
- env
- canonical_thread_id
- alias_key
- alias_type
- confidence
- created_at
```

唯一约束：

```text
(account_key, env, alias_key)
```

2. 定义 canonical ID：

```text
fb:<threadId>
```

3. 事件入库时解析别名：

- `fb-thread-<id>`
- `fb-thread:<id>`
- DOM 页面可解析出的 threadId
- 无法证明的会话进入 `待确认`

4. 禁止按姓名、内容、头像合并。

5. 历史数据一次性回填：

- 备份；
- dry-run；
- 生成冲突清单；
- 人工确认冲突；
- 幂等写入；
- 迁移报告。

6. 前端停止自行按 `threadId` 合并，改为使用后端 canonical conversation。

**交付物**

- alias 表
- canonical resolver
- 迁移脚本
- 冲突报告
- 新的 conversation API

**测试**

- Mohamed 双视图合并；
- 无法确认的会话保持独立；
- 发送 target 与 canonical 一致；
- 迁移可重跑且不产生重复。

**退出条件**

- 同一 thread 只产生一个业务会话视图。
- 发送器不再依赖前端拼接的 key。

---

### M3：Send Outbox 与交付对账

**任务**

1. 明确 MI 发送状态机：

```text
QUEUED → CLAIMED → SENDING → SENT_UNVERIFIED → CONFIRMED
                         ↘ FAILED / UNKNOWN
```

2. 增加发送审计字段：

```text
client_send_id
send_attempt
send_evidence_json
sent_at
delivery_synced_at
last_delivery_error
```

3. 浏览器出现 outbound 证据后，才调用 SR delivery。

4. SR delivery 使用 assistantMessageId + attempt + 幂等键。

5. 增加对账 worker：

- 只对 `SENT_UNVERIFIED` 重试 SR 确认；
- 不调用浏览器；
- 指数退避；
- 超过阈值转人工；
- `UNKNOWN` 永不自动重发。

6. 队列异常暂停，人工恢复；不因 SR 暂时不可达而把消息标记失败。

**故障注入验收**

- 浏览器发送成功后 MI 崩溃；
- 重启后保持 SENT_UNVERIFIED；
- 对账确认成功；
- 不重复发送；
- SR 不可达时队列保留。

---

### M5：统一前端 Shell

**任务**

- 以现有工作台 `console` 为壳。
- 增加统一导航：

```text
收件箱
诊断
系统装配
智能对话平台
```

- 提取共享设计系统：

```text
AppShell
Sidebar
Topbar
状态色
按钮
空状态
错误状态
```

- 引入 `/platform` 路由，迁移智能对话测试台页面。
- 路由级权限和环境标识。
- 不使用 iframe。

**交付物**

- 一套前端构建
- 一套登录态
- 一份设计 token
- 旧页面只保留只读/回退入口

**退出条件**

- 同一浏览器标签内可切换工作台与测试平台。
- 不再出现两套顶部导航和两套状态色。

---

### M6：页面迁移

迁移顺序：

1. 系统装配
2. 诊断中心
3. 发送队列
4. 智能对话测试平台
5. 收件箱

每页迁移必须同时完成：

- 加载状态；
- 空数据；
- 请求失败；
- 浏览器断开；
- 权限不足；
- 1280/1440/1920 视觉验收；
- 键盘可访问性。

**不修改**

- 后端业务状态语义；
- AI prompt；
- 发送安全限制；
- 交付规则。

---

### M7：灰度切换与旧入口下线

**步骤**

1. 新旧入口并存，只读演示。
2. 按 account/env 灰度到新入口。
3. 观察：
   - 发送成功率；
   - 交付确认率；
   - 未知状态数量；
   - 队列暂停次数；
   - 会话重复率；
   - 前端错误率。
4. 旧入口重定向，不双写。
5. 稳定后删除旧入口。
6. 保留回滚开关和数据库备份。

**回滚条件**

- 发送状态不一致；
- 会话身份合并错误；
- 跨环境数据泄露；
- 队列积压超过阈值；
- 登录失败。

---

## 6. 数据迁移策略

统一采用：

```text
Expand → Migrate → Switch → Contract
```

### Expand

先加字段/表，旧代码继续工作：

```text
canonical_thread_id
conversation_alias
sr_user_message_id
send_attempt
delivery_synced_at
env
```

### Migrate

- 备份；
- 幂等迁移脚本；
- dry-run；
- 行数和 checksum；
- 冲突清单；
- 人工确认；
- 迁移报告。

### Switch

- 读新结构；
- 写只写新结构；
- 旧字段只读兼容；
- 不做双写。

### Contract

- 确认无旧消费者；
- 删除旧字段和旧接口；
- 保留一个版本的回滚窗口。

---

## 7. 测试矩阵

### 单元与契约

- SR integration 契约；
- MI event/queue 状态机；
- alias 解析；
- delivery 幂等；
- BFF 错误映射。

### 集成

- MI event → SR message → AI reply；
- 浏览器模拟发送 → SR delivery；
- 翻译缓存；
- 队列暂停/恢复；
- 对账 worker。

### 故障注入

- 浏览器断开；
- SR 短暂不可达；
- MI 重启；
- 发送后进程崩溃；
- 重复请求；
- 旧响应晚到。

### UI/E2E

- 统一入口登录；
- 收件箱切换；
- 测试平台；
- 诊断中心；
- 1280 / 1440 / 1920；
- 无横向溢出、无重复标题、无重复状态。

---

## 8. 审核决策清单

实施前必须确认：

1. 合并层级：是否确认“服务解耦 + UI/BFF 合并”。
2. BFF：独立薄服务，还是暂由 MI 后端承载。
3. 登录：只支持单 operator，还是多账号/RBAC。
4. 环境：是否严格区分 local/test/prod 数据库与浏览器 profile。
5. 历史数据：迁移旧 MI 历史，还是只保留新数据。
6. 旧入口：是否要求 5173/5174 兼容。
7. Canonical ID 所有者：MI 还是新共享身份服务。
8. 发送队列是否保留 MI 为唯一发送事实源。

---

## 9. 建议批准顺序

先批准：

```text
M0 契约盘点
M1 登录与环境隔离
M2 Canonical ThreadId
M3 Send Outbox 对账
```

这四项是所有后续工作的地基。

UI 合并放在后面，避免在身份、环境和发送状态尚未稳定时做大规模前端搬迁。

---

# 附录 A：代码现状基线（供跨部门评审）

> 基线时间：2026-11-27  
> 说明：以下为当前仓库与服务实际结构，不包含将要新建的模块。

## A1. 服务与运行形态

| 系统 | 技术栈 | 当前端口 | 持久化 | 前端 |
|---|---|---:|---|---|
| 智能对话平台 SR | Java 21 / Spring Boot 3.3.5 | 8080 | MySQL `smart_dialogue` | `web-simple` Vite 5173 |
| 消息接入 MI | Python FastAPI | 8101 | SQLite `runtime/p05_workflow.sqlite3` | `console` Vue 3 5174 |
| 翻译 / AI | Python FastAPI + LangChain | 8000（内部） | 无业务库 | 由 SR 调用 |

当前 MI 已通过：

```text
P05_INTEGRATION_BASE_URL=http://127.0.0.1:8080
P05_INTEGRATION_TOKEN=...
P05_INTEGRATION_ACCOUNT_KEY=p07-account
```

连接 SR 真实实例。  
另有测试 SR 实例使用 `8082`，环境切换必须由配置和 BFF 统一管理，不能由前端决定。

### 关键边界

- SR 不持有浏览器会话；
- MI 不直接读 SR 的 MySQL；
- SR 和 MI 各自拥有数据库；
- 浏览器自动化只在 MI；
- AI 生成只在 SR；
- 当前没有统一登录，没有 BFF。

## A2. MI 代码地图

| 文件 | 责任 |
|---|---|
| `p05_01_service.py` | FastAPI 入口、运行控制、浏览器控制、事件/回复/队列/装配/翻译代理 |
| `p05_01_workflow.py` | `WorkflowEngine`、`WorkflowStore`、事件状态、批次、回复、发送状态、队列暂停、自动入队 |
| `p05_03_browser.py` | `BrowserObserver`、CDP 连接、当前会话观察、基线、threadId 解析 |
| `p07_02_integration.py` | `IntegrationHttpClient`、`IntegrationReplyProvider`、SR 消息/交付/装配/翻译通信 |
| `p07_05_browser_sender.py` | 目标会话导航、输入框校验、发送、DOM outbound 证据 |
| `p07_04_delivery.py` | DeliveryGate、配额与发送前检查 |
| `console/src/App.vue` | 工作台数据编排、轮询、筛选、操作 |
| `console/src/components/*` | AppShell、会话、聊天、草稿、诊断、装配 |
| `console/src/lib/status.js` | 回复发送状态映射 |
| `console/src/lib/diagnostics.js` | 诊断状态、链路、日志可读化 |

### MI 当前表

`event` / `identity`：

```text
event(event_key,event_id,client_message_id,event_json,state,result_json,uncertain,created_at,updated_at)
identity(kind,account_key,external_key,internal_id,confirmed,created_at)
```

工作流表：

```text
workflow_event(event_id,account_key,conversation_key,state,delivery_state,reason,
               batch_id,reply_id,manual_required,promoted_from,updated_at)
workflow_batch(batch_id,account_key,conversation_key,event_ids_json,content,state,
               delivery_state,provider_status,action,trace_id,latency_ms,reason,...)
workflow_reply(reply_id,batch_id,event_ids_json,content,action,status,delivery_state,
               trace_id,assistant_message_id,sr_user_message_id,user_id,conversation_id,
               client_send_id,send_status,send_evidence_json,sent_at,target_thread_id,created_at)
workflow_queue_state(id,paused_reason,approval_required,updated_at)
workflow_risk(id,event_id,allowed,reason,requires_manual,created_at)
```

### MI 当前消息状态

事件：

```text
OBSERVED / BUFFERING / PROCESSING / GENERATED / SUPPRESSED /
STALE / UNKNOWN / FAILED / HANDOFF
```

发送：

```text
QUEUED / CLAIMED / PENDING_SEND / SENDING / SENT_UNVERIFIED /
FAILED / UNKNOWN / DRY_RUN / PENDING_APPROVAL
```

队列：

```text
paused_reason
approval_required
```

## A3. SR 代码地图

| 文件/模块 | 责任 |
|---|---|
| `integration/IntegrationController.java` | Integration API 路由 |
| `integration/IntegrationService.java` | 身份绑定、thread 解析、消息提交、交付、装配、翻译 |
| `integration/IntegrationRepository.java` | integration_* 表和 profile |
| `message/MessageService.java` | 生成、zh_reference、翻译调用 |
| `message/MessageController.java` | 管理端消息和 zh-reference |
| `ai/TranslateClient.java` / `HttpTranslateClient.java` | 翻译模型调用 |
| `conversation/ConversationService.java` | 创建/重绑定会话 |
| `persona/*` | Persona / Version |
| `business/*` | Business / Version / Channel 关联 |
| `channel/*` | 私域渠道 |
| `web-simple/src/*` | 智能对话测试台 |

### SR 当前关键表

```text
integration_identity_binding
integration_thread_binding
integration_request
integration_profile
conversation
message
persona_template / persona_version
business_template / business_version
private_channel / business_channel_link
```

`conversation` 关键字段：

```text
id, operator_id, user_id, persona_id, prompt_version,
business_version_id, channel_ids, handoff_name/goal/value/constraints,
binding_mode, control_state, status
```

`message` 关键字段：

```text
id, operator_id, conversation_id, user_id, role, content, language,
status, action, delivery_state, delivery_mode, zh_reference, seq, trace_id
```

### SR 交付状态

```text
GENERATED / CONFIRMED / SUPPRESSED / UNKNOWN
```

MI 的 `send_status` 和 SR 的 `delivery_state` 是不同维度，不能合并成一个字段。

## A4. 当前 API 清单

### SR Integration API

```text
GET  /api/v1/integration/health
GET  /api/v1/integration/options
GET  /api/v1/integration/profile
PUT  /api/v1/integration/profile
POST /api/v1/integration/identity-bindings
POST /api/v1/integration/messages
GET  /api/v1/integration/messages/by-client-request-id/{id}
POST /api/v1/integration/messages/{assistantMessageId}/delivery
POST /api/v1/integration/translations
POST /api/v1/integration/translations/text
POST /api/v1/integration/channels
GET  /api/v1/integration/conversation-config
POST /api/v1/integration/profile/apply-to-conversation
POST /api/v1/integration/profile/apply-to-thread
```

### SR 管理 API（测试台使用）

```text
/api/v1/users/{userId}/conversations
/api/v1/conversations/{conversationId}/messages
/api/v1/conversations/{conversationId}/messages/{messageId}/zh-reference
/api/v1/personas
/api/v1/businesses
/api/v1/channels
```

### MI API

```text
/api/v1/status
/api/v1/browser/*
/api/v1/experiment/*
/api/v1/events/*
/api/v1/batches/*
/api/v1/replies/*
/api/v1/risk-records
/api/v1/logs
/api/v1/manual/*
/api/v1/observed/*
/api/v1/send-queue/*
/api/v1/settings/send-approval
/api/v1/integration/*  (代理 SR)
```

## A5. 当前调用链

```text
1. BrowserObserver
   → event
2. WorkflowEngine
   → 防抖 / 批次
3. IntegrationReplyProvider
   → SR /api/v1/integration/messages
4. SR
   → conversation/message/persona/business
   → AI 生成
5. MI
   → reply / targetThreadId / sr_user_message_id / assistant_message_id
6. 操作者审核或自动入队
7. BrowserSender
   → 目标 thread / 输入 / 点击 / DOM 证据
8. MI
   → SR /messages/{assistantId}/delivery
9. SR
   → delivery_state
```

## A6. 当前技术债与合并阻塞

| 位置 | 现状 | 影响 |
|---|---|---|
| 认证 | 无统一 session，SR 本地 operator，MI account key | 不能安全合并 UI |
| 环境 | MI 单 SQLite；SR 8080/8082 两个实例 | 测试/真实可能混用 |
| 会话身份 | 前端 `conversationGroups` 临时按 threadId 合并 | 后端仍有两套 key |
| 消息映射 | 新增 `sr_user_message_id`，历史 reply 为空 | 旧消息翻译只能文本兜底 |
| 发送一致性 | MI outbox + SR delivery，尚无对账 worker | 可能出现 SENT_UNVERIFIED 长期悬挂 |
| BFF | 前端直接请求 MI，MI 再代理 SR | 无统一鉴权、缓存和错误格式 |
| 前端 | `console` 与 `web-simple` 两套 Shell/设计系统 | 不能直接合并 |
| 测试入口 | 5173 / 5174 双入口 | 导航、登录和状态割裂 |

## A7. 代码变更对照表

| 里程碑 | 主要新增/修改 | 不改动 |
|---|---|---|
| M1 | BFF auth/session、operator/account/env 中间件、登录页 | SR 生成逻辑 |
| M2 | MI `conversation_alias`、resolver、迁移脚本、conversation API | SR 消息生成 |
| M3 | MI reply 发送字段、队列 worker、reconcile worker、SR delivery 幂等入口 | 浏览器发送语义 |
| M4 | BFF snapshot、ETag、错误映射、路由 | 两个领域服务内部 |
| M5 | unified frontend shell、设计 token、路由 | 页面业务逻辑 |
| M6 | 逐页迁移组件 | 状态枚举 |
| M7 | 反向代理、重定向、回滚开关 | 业务表结构 |

## A8. 外部配置与密钥

当前存在：

```text
INTEGRATION_API_TOKEN
INTEGRATION_ALLOWED_ACCOUNT_KEYS
INTEGRATION_DEFAULT_PERSONA_ID
INTEGRATION_DEFAULT_PROMPT_VERSION
P05_INTEGRATION_BASE_URL
P05_INTEGRATION_TOKEN
P05_INTEGRATION_ACCOUNT_KEY
P05_AUTO_SEND_ENABLED
```

合并后这些配置必须由服务端/BFF 管理：

```text
浏览器、前端、开源页面均不能看到 Integration Token
```

## A9. 当前已验证能力

- SR 集成消息提交、身份绑定、thread 绑定；
- Integration Profile 保存与应用到会话；
- 人设/业务/渠道装配；
- 发送审核开关；
- 串行发送队列、CLAIMED 原子领取、队列暂停；
- 发送前异常 UNKNOWN 的受控解除；
- 按需翻译 + SR message cache；
- 诊断中心事件/链路/JSON；
- 1280 / 1440 / 1920 工作台和诊断布局。

## A10. 评审需要确认的代码边界

1. `integration_profile` 是否确认归 SR；
2. `conversation_alias` 是否确认归 MI；
3. `workflow_reply` 是否继续作为发送 outbox；
4. BFF 是否允许由 MI 后端临时承载；
5. 旧 MI `event` 是否保留；
6. `sr_user_message_id` 是否只对新消息生效；
7. 测试环境是否需要单独数据库和浏览器 profile；
8. 统一前端是否允许直接引用 `web-simple` 组件，还是先复制再逐步抽象。

---

## 附录 B：建议评审顺序

```text
1. 领域边界和数据库所有权
2. 登录 / env / account 隔离
3. canonical thread alias
4. 发送 outbox 与对账
5. BFF 形态和 API 契约
6. 统一前端迁移顺序
7. 灰度与回滚
```

前四项未确认前，不建议开始统一前端页面搬迁。
