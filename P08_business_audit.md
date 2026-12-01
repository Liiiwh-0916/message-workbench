# P08 业务链路审计与功能缺口排查

**审计日期**：2026-11-25  
**审计范围**：消息接入系统 MI（本工作区）与智能回复系统 SR（`backend-java`）  
**审计方式**：只读代码、接口、数据库 schema、运行日志、已有联调记录与本地故障记录  
**本轮不修改业务代码**。

> 代码根目录：
>
> - MI：`/Users/apple/Downloads/自动化回复工作流`
> - SR：`/Users/apple/Documents/deepseek-harness/default-workspace/06-apps/backend-java`
>
> 证据等级严格区分：`MOCK`、`SYNTHETIC`、`LOCAL_HTTP`、`OBSERVED`、`REAL_INBOUND_MANUAL`、`REAL_SEND`。  
> 本轮**没有 REAL_SEND**（未在 Messenger 实际发送），也没有把模拟确认当成真实交付成功。

---

## 0. 审计结论摘要

| 结论项 | 结论 |
|---|---|
| 当前可用的真实业务能力 | 操作者把真实消息人工录入 MI，MI 调 SR 生成回复，操作者人工发送并在控制台确认 |
| 当前是否自动发现多个聊天对象 | **否**。浏览器观察器只观察当前打开的一个 Messenger 页面 |
| 当前真实 OBSERVED 消息是否自动进入 SR | **否**。`WorkflowEngine.observe()` 只写 `OBSERVED`，不进入防抖/Provider |
| 当前是否自动发送 Messenger | **否**。没有发送适配器，只有人工复制发送 |
| 当前是否可信地确认交付 | **否**。控制台/API 的布尔人工确认可直接把 SR 改为 `CONFIRMED`，没有平台可信回执 |
| 一账号多用户/多会话的 SR 能力 | 已有；SR 绑定、会话、记忆、历史隔离已通过测试 |
| MI 自动多会话接入 | 不完整；当前只读观察单页，且存在会话归属缺陷 |
| 最大风险 | 跨会话归属错误、OBSERVED 与业务链路断点、无可信交付结果、无持久化对账 |
| 外部平台授权 | 个人账号只读浏览器观察；无官方 Page/Webhook/收件箱/发送授权，自动能力 **BLOCKED** |

**当前总体状态：PARTIAL。**

---

## 1. 当前真实业务流程图

### 1.1 实际可运行的人工辅助链路

```mermaid
flowchart TD
    FB[Facebook / Messenger 个人账号] -->|人工阅读或人工复制| C[控制台 人工辅助]
    FB -->|当前页面 DOM 只读| BO[BrowserObserver]
    BO -->|OBSERVED 仅落库| OBS[MI workflow_event OBSERVED]
    OBS -.->|没有桥接| Q[防抖/任务队列]
    C -->|POST /manual/messages| M[WorkflowEngine.submit_manual]
    M -->|manual_assisted / operator_verified| G[ConversationGovernor 防抖]
    G -->|3s 静默或 max wait| R[RiskGuard]
    R -->|允许| P[IntegrationReplyProvider]
    P -->|bind + submit| SR[SR Integration API]
    SR -->|身份/会话/记忆/Persona| SRG[SR 生成回复]
    SRG -->|GENERATED| MI[MI workflow_reply]
    MI -->|控制台审阅| H[操作者]
    H -->|人工发送| FB2[Messenger 目标聊天]
    H -->|人工点击确认| D[POST /manual/delivery]
    D -->|当前实现| SRD[SR delivery = CONFIRMED]
    H -.->|缺少可信回执| TRUSTED[平台可信发送结果]
    TRUSTED -.->|未实现| SRD
```

### 1.2 自动环节、人工环节、缺口

| 环节 | 当前性质 | 说明 |
|---|---|---|
| 当前聊天页面观察 | 自动但只读 | `BrowserObserver` MutationObserver；不发现列表其他线程 |
| 消息列表发现 | 未实现 | 无 sidebar/thread 列表扫描 |
| 真实 OBSERVED → 业务队列 | 未实现 | `observe()` 只写 OBSERVED |
| 防抖、批次、RiskGuard | 自动 | 只对 manual/synthetic 等 eligible 事件工作 |
| MI → SR 生成 | 自动 | IntegrationReplyProvider 调用正式 Integration API |
| SR 生成结果回控台 | 自动 | reply 落库并轮询展示 |
| Messenger 发送 | 人工 | 没有发送适配器 |
| 交付确认 | 人工 | 当前由操作者布尔确认，不是平台回执 |
| 全局停止 | 部分 | 停止引擎，但浏览器观察器需单独断开 |

---

## 2. 消息获取审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 获取整个消息列表 | **MISSING** | `p05_03_browser.py: BrowserObserver.connect()` 160-181，要求恰好一个 Messenger page；`INSTALL_SCRIPT` 33-70 只扫描当前 `[role="article"]` | 本地页面只有当前会话；控制台会话来自本地事件而非平台列表 | 没有侧边栏/列表遍历；不能发现未打开聊天 | 是（P0，需官方或明确授权的列表来源） |
| 发现其他聊天对象新增消息 | **MISSING** | 同上；`_poll_once()` 309-342 只读当前 target | 只有用户手动切换页面时才可能观察到新页面文章 | 无自动切换；切换后仍使用旧 conversationKey | 是（P0） |
| 区分入站/出站/未知 | **PARTIAL** | `p05_03_browser.py:42-51`：中文“你发送了”/`你:`判断；其余未知 | 实测 `evt_8e725...` 为 outbound，`evt_fcdc...` 为 inbound；页面内容曾为 `helo`，事件正文却是 `Mohamed` | 语言/aria 启发式；解析错误；方向不明会 low | 是（P0，观察正确性） |
| 准确获取正文与唯一标识 | **PARTIAL** | `p05_03_browser.py:37-50` 取 `[data-message-id]`；正文先取 article text，再由 `extract_content()` 20-28 优先 aria 后缀 | 新解析函数已有 2 个单测；历史事件 `evt_fcdc...` 正文仍为 `Mohamed`（错误），实际页面为 `helo`；source_message_id 存在 | 历史错误已落库；当前正文解析修复后需重新连接验证 | 是（P0，数据正确性） |
| 历史消息、未读、未回复 | **MISSING** | `INSTALL_SCRIPT` 初始只做 baseline（54-61），不读取历史/未读；无未回复 API | 控制台事件从 baseline 之后的 DOM 开始；没有历史/未读数据源 | 不能补抓关闭页面期间的历史；无列表 API | 是（P1/P0，业务要求） |
| 刷新/断线/重连丢失或重复 | **PARTIAL / UNVERIFIED** | `p05_03_browser.py:274-307` 重新注入并 rebaseline；`p03_02b.py:233-237` 用 source_message_id 去重 | P05-03F fixture / 现有测试；无真实中途断线列表级验证 | 重连后 baseline 可能跳过消息；页面切换归属错误；未做真实平台重连验收 | 是（P1） |
| 平台授权与账号类型 | **BLOCKED** | `BrowserObserver` 使用 BitBrowser API `http://127.0.0.1:54345`，profile `TEST`；无 Page token/webhook | 当前是个人 Messenger 账号；页面标题 `Messenger \| Facebook`；无官方 Page 授权 | 只能读个人页面；不能把 DOM 观察当官方授权 | 是（外部授权） |

### 2.1 关键实锤：切换聊天后会话归属错误

实测页面从 **Andre Lwh** 切换到 **Mohamed Omar** 后，平台 URL：

```text
https://www.facebook.com/messages/e2ee/t/1139321938682572
```

但运行事件：

```text
event_id        evt_fcdcb43f8f804ab0a33b2efaf0735c1b
source          bitbrowser_dom
direction       inbound
conversation_key dom:9c664cd066138ebf15cef218
content         Mohamed
actual page     Mohamed Omar: helo
```

`conversationKey` 只在 `connect()` 时从 URL 计算（`p05_03_browser.py:207-213`），`_poll_once()` 没有在 URL 变化时更新；raw 写入仍使用 `self._status["conversationKey"]`（`p05_03_browser.py:338-342`）。  
**这会把 A 聊天窗口里看到的新消息归到 B 会话，是 P0 数据隔离风险。**

---

## 3. 自动触发审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 真实 OBSERVED 进入业务处理 | **MISSING（有意只读）** | `p05_01_workflow.py:405-419` `observe()` 只 `save_event(OBSERVED)`；不调用 governor/tick | 实际 Mohamed 消息 `state=OBSERVED`，无 batch、无 reply | 观察与业务处理没有桥接 | 是（P0，若目标是自动回复） |
| 哪些仍需人工 | **PARTIAL（当前设计）** | `p05_01_service.py:189-209` manual message/delivery；控制台 530-570 | 真实 Mohamed `helo` 由操作者手工录入后生成 | 人工复制/录入、人工发送、人工确认 | 是（在无授权阶段） |
| 是否必须人工重录 | **是（当前）** | `submit_manual()` 335-368；`IntegrationReplyProvider` 141-171 | `output/p08_01_mohamed_generated.json` | 真实消息不会自动入 SR | 是（需官方 trigger） |
| 消息获取到 SR 缺少的模块 | **MISSING** | 无 list/webhook → verified identity → eligible queue bridge；`p03_02b.py:184-208` 要求 manual/verified/synthetic 才 eligible | 观测事件 identity low、eligible=false；manual 才 eligible | 缺来源适配、身份校验、自动入队 | 是（P0/P1，取决于授权） |
| 自动触发授权与身份校验 | **BLOCKED** | 只有 `X-Integration-Token` / `X-Account-Key` 用于 MI→SR，不是 Facebook 身份；个人账号无 Page OAuth | 无 Page/Webhook 配置；无 official sender ID | 不能验证外部平台身份 | 是（外部授权） |

---

## 4. 一对多会话审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 一账号同时管理多个聊天对象 | **PARTIAL** | SR `IntegrationService.bind()/resolveThread()`；MI manual thread/external | P07 `output/p07_02_http.json` 10 用户；P08 dry-run 3 线程；真实仅 2 个可见聊天 | MI 自动来源只一页；真实 3 用户未完成 | 是（P0 业务） |
| 外部身份标识可靠性 | **PARTIAL** | SR `IntegrationService.bind()` 79-110 以 `accountKey + externalUserId` 幂等；MI `submit_manual` 335-368 由操作者提供 external ID | A6 绑定幂等；P08 manual 3 用户；真实 Mohamed 使用手工 ID | OBSERVED identity low；手工 external ID 可能拼错；没有平台 verified ID | 是（P0/P1） |
| 复用已有 SR 用户及业务会话 | **IMPLEMENTED** | SR bind/thread；`IntegrationService.submit()` 132-149；`resolveThread()` 271-295 | P07 10 用户唯一 userId/conversation；A6 tests | 无（SR 范围） | 否（已具备，复用） |
| 同一聊天对象重复创建 | **IMPLEMENTED（SR）** | `IntegrationRepository.findIdentity`；`IntegrationService.bind()` 84-108；clientBinding idempotency | A6 `oneAccountCanBindMultipleUsersIdempotently`；P07 binding 重复 | 手工输入不同 external ID 会新建；需操作规范 | 否（无需重写 SR） |
| 不同会话消息/状态/回复串用 | **PARTIAL** | SR 会话隔离；MI per-conversation governor；但观察器 conversationKey 不更新 | 实测 Mohamed 消息落 Andre 的 `dom:9c...`；P08 dry-run 隔离通过 | **P0 归属错误**；SR 本身隔离正常 | 是（P0，MI 会话归属） |
| 并行/串行 | **IMPLEMENTED** | `p05_01_workflow.py:490-500` 线程池并发；`ConversationGovernor` 每会话 `generating` 状态（`p04_02a.py:252-290`） | P07 10 并发；P06 contract `test_slow...`；P04 debounce tests | 观察器不进入队列，所以只对 manual/synthetic 生效 | 否（已有能力） |

---

## 5. 防抖与任务调度审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 连续消息聚合 | **IMPLEMENTED** | `p04_02a.py:252-290`；`WorkflowEngine.tick()` 473-517 | `test_p04_02a`；P08 A 两条 → 1 个 2 事件批次 | 只对 eligible 来源 | 否（已实现） |
| 不同用户防抖独立 | **IMPLEMENTED** | `ConversationGovernor._key(account, conversation)` 224-232 | P04/P05 tests；P08 3 线程 | 观察器归属错误会破坏独立性 | 是（先修归属） |
| AI 期间新消息 | **IMPLEMENTED** | `ConversationGovernor.complete()` 310-327，版本变化 → STALE | `test_new_message_during_generation_makes_reply_stale` | 只对已入队事件 | 否 |
| 过期回复 | **IMPLEMENTED** | `p04_02a.py:310-327`；`WorkflowEngine._finish_batch` 562-583 | P05/P06 tests | 本地能力；真实手工链路已有 | 否 |
| 单用户超时不阻塞其他 | **IMPLEMENTED** | `p05_01_workflow.py:490-500` 线程池；`ProviderReply` 超时映射 | `tests/test_p06_contract.py:135` slow/fast；P07 并发 | 不覆盖真实平台断线 | 否（能力已具备） |
| 重启恢复待处理 | **PARTIAL** | `WorkflowEngine.__init__` 273-275；`WorkflowStore.mark_processing_unknown` 205-208；`ConversationGovernor.restore` 346-360 | P05/P04 restart tests；P07/P08 SR restart | pending 恢复；inflight→UNKNOWN；**没有持久化 clientRequestId 的 MI outbox** | 是（P0/P1） |
| 重复模型/消息丢失 | **PARTIAL** | 去重 `p03_02b.py:233-237`；批次一次 provider；重启 UNKNOWN 不重放 | P06 acceptance；P07 response-loss | 无持久 request 映射；观察器 baseline/归属问题 | 是（P0/P1） |

---

## 6. Integration API 审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| MI 使用正式 Integration API | **IMPLEMENTED** | `p07_02_integration.py:119-171`；`p05_01_service.py:108-124` `P05_PROVIDER=INTEGRATION` | P07 10 用户真实 HTTP；P08 Mohamed | 默认仍是 MOCK；需显式配置 | 否（配置/部署） |
| 五个接口全部接入实际工作流 | **PARTIAL** | `IntegrationHttpClient` 35-116 全部方法；实际 `reply()` 仅 bind+submit 141-171；`confirm` 由 manual 370-403；health 未调用；query 仅在故障脚本 | P07/P08 HTTP 结果；P08 manual | health 未用于可用性；query/confirm 未进入自动恢复 | 是（P1） |
| 用户/会话/消息/回复关联 | **IMPLEMENTED** | SR `IntegrationService.submit()` 118-189；`MessageRepository.insertAssistantIfLeaseValid()` 75-121；MI `workflow_reply` 178-188 | A6/P07 唯一 user/conversation/assistant；P08 Mohamed | 观察器归属错误 | 是（先修来源） |
| HTTP 超时/响应丢失/服务重启恢复 | **PARTIAL** | `IntegrationReplyProvider` 168-171 映射 UNKNOWN；`IntegrationHttpClient` 43-69；SR request 幂等 118-163 | P07 response-loss/restart；P08-SR restore；P06 tests | **MI 不持久化 clientRequestId → batch/assistant 的映射**；无法生产级自动对账 | 是（P0） |
| SR 业务动作处理 | **IMPLEMENTED** | `IntegrationReplyProvider._map` 173-205；SR action state | P07/P08 actions CHAT/ANSWER/SILENT/STOP; A6 suppressed/unknown | 观察器不触发；手工路径正常 | 否（核心已具备） |
| 旧接口/实验脚本依赖 | **PARTIAL** | `p05_reply_provider.py:123-...` legacy HttpReplyProvider/ExistingAiClient；`p03_*` 脚本；默认 Mock | P07 integration provider 已使用正式 API；代码仍保留 legacy | 旧接口未删除，默认不是 Integration；需部署显式切换 | 是（P1 清理/配置，非业务核心） |

### 6.1 五接口现状

| 接口 | 代码/接入 | 实际调用 | 状态 |
|---|---|---|---|
| `GET /health` | Controller 36-40；MI 71-72 | 未在 MI 主流程调用 | PARTIAL |
| `POST /identity-bindings` | Controller 49-57；MI 133-139 | 每次 provider 首次绑定 | IMPLEMENTED |
| `POST /messages` | Controller 72-81；MI 85-98 | 主生成路径 | IMPLEMENTED |
| `GET /by-client-request-id` | Controller 83-89；MI 100-102 | 故障/P07 脚本、人工对账，无自动恢复 | PARTIAL |
| `POST /delivery` | Controller 98-105；MI 104-116 | 仅人工确认脚本/控制台 | PARTIAL |

---

## 7. 回复发送审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 实际授权发送适配器 | **MISSING / BLOCKED** | 全仓库无浏览器点击/`Input.dispatch`/平台发送；`BrowserObserver` 只有 `Runtime.evaluate` | 真实 Mohamed 回复只到 `GENERATED`，未发送 | 没有发送通道；平台授权缺失 | 是（外部授权） |
| 生成后人工复制发送 | **IMPLEMENTED（人工）** | Console `App.vue` 714-730 人工发送按钮；`p08_01_final_report.md` | 操作者确认流程；尚未完成真实发送 | 依赖人工；容易漏发/错发 | 否（当前模式） |
| 回复关联原始对象 | **PARTIAL** | SR userId/conversationId 关联；MI manual reply 178-188 | P08 Mohamed user 45427/conversation 45169；P07 | 观察器会话归属错误；手工 external ID 可能错 | 是（P0） |
| 发送前版本/停联/权限 | **PARTIAL** | 生成时 SR `MessageService` 337-338 / `ReplyLimiter`；发送确认无 contact/quota 检查；`DeliveryGate` 未接入 | 生成侧 stop tests；交付 API 可无接触校验确认 | 交付时可能已经停联/超时/版本变化 | 是（P0） |
| 人工已回复时取消待发送 | **MISSING** | 无 cancel API/状态；`WorkflowEngine.stop` 只取消 buffered | 无实现/测试 | 已生成回复可能仍被人工确认/重复发送 | 是（P1） |
| 重复/错误/跨会话发送风险 | **PARTIAL** | 无发送器；manual confirm 校验 user/conversation/attempt（SR 225-236）；控制台按 selectedReply | 跨用户测试 A6；P08 manual | 布尔确认、观察器归属错误、无 outbox | 是（P0/P1） |

---

## 8. 交付确认审计

| 业务环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| GENERATED/CONFIRMED/SUPPRESSED/UNKNOWN | **IMPLEMENTED** | SR `MessageRepository` 75-121/170-183；IntegrationController 91-105 | A6/JAVA 397；P07/P08 | 状态语义基本完整 | 否（核心） |
| 可信实际发送结果 | **MISSING** | 无平台发送适配器；SR delivery 204-269 接受调用方状态；MI manual 370-403 由点击触发 | Mohamed `GENERATED` 未发送；P08 dry-run 模拟 | 没有平台回执/证据；只凭人工布尔 | 是（P0） |
| 是否仅凭布尔确认 | **是（当前实现）** | `p05_01_service.py:200-209`；`WorkflowEngine.confirm_manual_delivery` 370-403；Console 724-728 | 模拟确认 3 条；Mohamed 未确认 | **高危**：可把未真实发送标为 CONFIRMED | 是（P0） |
| 确认接口失败恢复 | **PARTIAL** | SR 状态转换幂等 238-258；MI 无持久 outbox/自动重试 | P07 delivery tests；P08 manual | 确认失败后无持久化待对账记录 | 是（P1/P0） |
| 未发送是否污染历史/摘要 | **IMPLEMENTED（SR）** | `MessageRepository.recentCompleted` 299-307；`ConversationMemoryService` 43/55/79；`lastAssistantAction` 329-334 | A6 `externalGeneratedIsNotHistoryUntilConfirmed`；P07 | 观察器 misattribution 不影响 SR；但交付误确认会污染 | 否（已有）但需配合可信门禁 |
| UNKNOWN 导致重复发送 | **PARTIAL** | `p07_04_delivery.py:38-60` 设计为 UNKNOWN 不发送；但未接入；SR UNKNOWN→CONFIRMED 允许 | 交付门禁单测；实际 manual 端点不使用 | 门禁是孤立模块，生产路径可绕过 | 是（P0） |

### 8.1 关键证据：交付门禁未接入

`p07_04_delivery.py:38-60` 定义了 `DeliveryGate`，`:62-90` 定义了 `PlatformSendQuota`；但：

```text
grep -R "DeliveryGate|PlatformSendQuota" --exclude-dir=tests .
→ 仅 p07_04_delivery.py 本身
```

控制台按钮直接调用 `POST /manual/delivery`，`WorkflowEngine.confirm_manual_delivery` 直接调用 SR `confirm_delivery`。  
因此当前没有经过版本/停联/配额/可信结果的统一发送门禁。

---

## 9. 平台风控审计

| 环节 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 账号/消息访问授权 | **PARTIAL** | MI→SR token/account；`IntegrationService.assertAccess` 63-75；`BrowserObserver` 个人账号 | A6/P07；无 Page 授权 | 只保护 MI→SR，不保护 Facebook 来源 | 是（来源授权/Page） |
| 平台发送限额 | **MISSING（实际发送）** | `PlatformSendQuota` 62-90 未接入；SR `ReplyLimiter` 31-60 是生成计数；`QuotaService` 76-107 是模型请求配额 | 单测；无真实发送 | 生成配额≠平台发送配额；无发送闸门 | 是（P0，若开放发送） |
| 用户停联保护 | **PARTIAL** | 生成时 `MessageService` 337-338、stop tests；SR delivery 204-269 无 contact 检查 | P04/P05/A6；交付确认未检查 | 停联后仍可人工确认 GENERATED 回复 | 是（P0） |
| 重复消息拦截 | **IMPLEMENTED（MI）** | source_message_id/test key；`p03_02b` 233-237；manual key 335-368 | P04/P06/P08 dedupe | 观察器来源 ID 存在；解析归属错误 | 否（能力已具备） |
| 人工暂停/接管 | **PARTIAL** | `experiment/stop` 174-178；Risk snapshot PAUSED；console start/stop | P05 tests | `/experiment/stop` 只停引擎，浏览器观察器仍可继续 OBSERVED；无 per-conversation pause | 是（P1/P0 安全） |
| 登录失效/安全验证 | **PARTIAL** | `_safety_check` 147-158；observer disconnect | 本地 safety tests；未做真实登录失效 | 无自动登录/恢复流程；仅暂停 | 是（P1） |
| 浏览器断线/熔断 | **PARTIAL** | `_run` 228-272 重试/断开；`_close_transport` | P05-03F/现有测试 | 无列表级断线、重连丢消息验证 | 是（P1） |
| 全局紧急停止 | **PARTIAL** | `p05_01_service.py:174-178` 只 `engine.stop`；浏览器停止另有 `/browser/disconnect` 163-165 | 控制台“停止实验”不保证停止观察器 | **全局停止不彻底** | 是（P0 安全） |
| 规避平台检测 | **NOT CLAIMED** | 无指纹/延时绕过实现；BitBrowser 是既有运行环境 | — | 不能把固定延时视为可靠风控 | 不作为方案 |

---

## 10. 控制台与实际使用审计

| 能力 | 当前状态 | 代码证据 | 验证证据 | 存在问题 | 是否必须补齐 |
|---|---|---|---|---|---|
| 展示多个聊天对象 | **PARTIAL** | `console/src/App.vue` 80-119 会话聚合；手动 threads | P08 dry-run 3；真实 Mohamed/Andre 2 | 列表来自本地事件；不来自平台收件箱 | 是（P1/P0） |
| 待处理/处理中/待发送/已发送/异常 | **PARTIAL** | 状态标签 `stateLabels` 30-40；delivery 显示；reply | 控制台截图；P08 | 没有独立“待发送”队列和发送结果字段；CONFIRMED 依赖点击 | 是（P1） |
| 人工暂停/恢复/接管 | **PARTIAL** | start/stop 167-178；No per-conversation takeover | 现有测试 | 全局停止未停浏览器；无接管分配 | 是（P1/P0 安全） |
| 完整处理链路 | **PARTIAL** | event/batch/reply/risk tabs | 控制台截图 | 缺少 outbox、自动对账、发送证据 | 是（P1） |
| 脚本操作 | **PARTIAL** | `start.sh`/`stop.sh`；console API | 本地运行 | 真实聊天切换必须人工；无平台列表 | 是（P1） |
| 独立启动/停止/配置/部署 | **IMPLEMENTED（本地）** | start.sh/stop.sh；env integration; deployment docs | 8101/5174/8082 运行 | 生产 Token/Persona/账号需配置；无正式部署编排 | 否（本地能力） |

---

## 11. 剩余功能清单

### P0 — 影响核心业务闭环，必须解决

| 编号 | 功能 | 当前状态 | 说明 | 实现方式 |
|---|---|---|---|---|
| P0-1 | 观察器会话归属与正文/方向正确 | **PARTIAL/缺陷** | 切换聊天后 `conversationKey` 不更新，Mohamed 消息落入旧会话；历史正文错误 | 修改现有 `BrowserObserver`，不新增来源模块；每次 poll 从当前 URL 更新 conversationKey，切页 rebaseline；用 `data-message-id` + aria 正文；补真实切换回归 |
| P0-2 | 可信交付结果与发送门禁 | **MISSING** | 当前布尔人工确认可直接 CONFIRMED；无停联/版本/配额/可信回执校验 | 接入现有 `DeliveryGate` + `PlatformSendQuota`；人工确认必须携带发送证据/摘要；无证据只能 UNKNOWN；不可仅凭布尔 |
| P0-3 | MI 持久化请求/回复映射与 UNKNOWN 自动对账 | **MISSING** | `IntegrationReplyProvider.requests` 仅内存；重启后无 clientRequestId 映射；P07 fault 测试靠脚本保留变量 | 在 MI SQLite 持久化 `clientRequestId ↔ batch ↔ assistantMessageId`；超时/重启用原 ID 查询；不换 ID；人工可见待对账 |
| P0-4 | 真实来源/自动触发 | **BLOCKED / MISSING** | 只观察当前页；OBSERVED 不入业务；无列表/webhook | 需官方 Page/收件箱授权后接 webhook/list；在授权前保持人工辅助，不继续浏览器规避 |
| P0-5 | 真实发送与可信回执 | **MISSING / BLOCKED** | 没有发送适配器；无平台回执 | 需官方发送授权；实现 sender adapter；否则保持人工发送，但必须禁止误 CONFIRMED |
| P0-6 | 全局停止彻底性 | **PARTIAL** | `/experiment/stop` 只停引擎，浏览器 observer 仍在写 OBSERVED | 停止实验时同时断开/暂停 observer；恢复需显式连接 |

### P1 — 影响稳定性与实际运营

| 编号 | 功能 | 说明 | 实现方式 |
|---|---|---|---|
| P1-1 | 列表/未读/历史消息获取 | 当前只当前页、只 baseline；无历史/未读 | 官方来源列表 API 或明确授权的只读列表；不做 DOM 规避 |
| P1-2 | 断线/刷新/多页重连一致性 | 重连 baseline 可能跳过；无列表级验证 | 在现有 observer 上做会话游标、消息 ID 去重、切页 rebaseline |
| P1-3 | 发送取消/人工接管/待发送队列 | 已生成回复可能被人工误确认；无取消 | 在现有 workflow 加 `CANCELLED`/`PENDING_SEND` 状态；不重写防抖 |
| P1-4 | 发送配额/停联在交付时复核 | 生成时校验，确认时不校验 | 复用 `RiskGuard`/`DeliveryGate`；接入停联和平台窗口 |
| P1-5 | 五接口健康/对账/恢复接入实际运行 | health 未用，query/confirm 未自动接入 | 复用现有 `IntegrationHttpClient`；增加 outbox worker；不新增业务模块 |
| P1-6 | 观察器会话切换/多对象真实回归 | 只有单页测试 | 用真实两个聊天对象做切换、断线、刷新；记录事件归属 |
| P1-7 | 控制台队列/发送状态 | 当前查看生成结果，无待发送/发送证据 | 复用 event/reply 表，增加状态列和确认证据展示 |

### P2 — 体验优化，可以延期

| 编号 | 功能 | 说明 |
|---|---|---|
| P2-1 | 旧 `HttpReplyProvider`/P03 实验脚本清理 | 不影响当前 Integration 路径，但容易误用 |
| P2-2 | 控制台视觉/筛选/统计 | 已有基础，可后续优化 |
| P2-3 | 英文/多语言 DOM 文案适配 | 当前方向识别依赖中文 UI |
| P2-4 | 指标面板与审计导出 | 现有日志/JSON 足够本地验收 |

---

## 12. 最小实施路线

> 原则：不改 SR 的 Prompt/记忆/用户管理；不重写 MI 防抖/并发；不先做浏览器规避。
> 只有 P0 完成且外部授权明确后，才进入自动多聊天对象。

### 阶段 0：授权/范围确认（不写代码）

- **目标**：确定账号类型（个人号/Page）、官方消息读取权限、发送权限。
- **依赖**：Facebook Page/账号管理员授权、webhook/Graph 权限、发送权限。
- **验收标准**：能合法获取消息列表/发送回执，或明确只做人工辅助。
- **停止条件**：无官方消息/发送授权 → 冻结为人工辅助版本，不继续自动列表/发送工程。

### 阶段 1：修复 MI 观察正确性（P0-1）

- **目标**：当前打开的聊天必须有正确 conversationKey、正文、方向；切页后不串会话。
- **修改范围**：`p05_03_browser.py` 的 URL → conversationKey、rebaseline、正文/aria 解析；不新增业务模块。
- **依赖**：现有 BitBrowser/CDP；不需要平台发送权限。
- **验收标准**：
  - 两个真实聊天对象来回切换，事件 `conversation_key` 与当前 thread 一致；
  - 不出现 Mohamed 消息落 Andre；
  - `source_message_id` 去重；刷新/重连不重复；
  - OBSERVED 仍不自动进 SR（此阶段不改变触发策略）。
- **停止条件**：若无法可靠区分聊天对象，停止自动触发，仅人工录入。

### 阶段 2：持久化请求/对账（P0-3）

- **目标**：任何 MI 重启、HTTP 超时、响应丢失都能用原 clientRequestId 找到 SR 结果。
- **修改范围**：MI SQLite 增加 outbox/request 映射（复用 WorkflowStore 已有 SQLite，不新增基础设施）；`IntegrationReplyProvider` 写 request；启动恢复查询；不改变 SR API。
- **依赖**：SR 已有 query 接口与 request 表；现有 fault 结果。
- **验收标准**：
  - 生成成功但响应丢失 → MI 记录 UNKNOWN，原 ID 查询到同一 assistant；
  - 重启后待对账可见；不生成新 ID、不重复模型；
  - 失败不丢用户消息。
- **停止条件**：SR 无 query/幂等保证时不进入自动重试。

### 阶段 3：可信交付/人工安全（P0-2 + P0-6）

- **目标**：不允许仅凭布尔确认 CONFIRMED；停联/版本/配额在发送前复核；全局停止彻底。
- **修改范围**：接 `p07_04_delivery.DeliveryGate`/`PlatformSendQuota`；`manual/delivery` 增加证据；`experiment/stop` 同步 observer；不改 SR 生成逻辑。
- **依赖**：可信发送证据来源（人工界面或未来 sender adapter）。
- **验收标准**：
  - 无可信结果→UNKNOWN，不 CONFIRMED；
  - 停联/版本/配额错误→拒绝；
  - 停止实验后 observer 不再观察；
  - 重复确认幂等。
- **停止条件**：没有可信发送结果时，不得开放自动 CONFIRMED。

### 阶段 4：官方来源/自动触发（P0-4）

- **目标**：一个账号的多个聊天对象新消息自动进入 SR。
- **修改范围**：新增官方 webhook/list source adapter（这是唯一允许的新模块）；复用现有 EventRegistry/Governor/RiskGuard/IntegrationProvider。
- **依赖**：Page/官方消息权限、身份映射、发送授权。
- **验收标准**：
  - 3 个真实对象、各自独立 userId/conversation；
  - 无跨会话污染、无重复、停联生效；
  - 未确认回复不入历史；
  - 发送结果可信才 CONFIRMED。
- **停止条件**：授权不足 → 不实现浏览器自动点击/发送规避；保持人工辅助。

### 阶段 5：真实发送适配器（P0-5）

- **目标**：授权渠道准确发送到对应对象，取得可信结果。
- **依赖**：官方发送权限/接口。
- **验收标准**：3 用户真实发送成功；无错误发送；配额/停联/取消生效。
- **停止条件**：无授权则不开放发送。

**最短路径结论**：先做 P0-1 + P0-3 + P0-2（来源正确、可对账、不可虚假确认），再评估 P0-4/P0-5 授权；P0-4/P0-5 未授权前，人工辅助版本冻结。

---

## 13. 最终结论（直接回答）

### 1. 当前系统实际能做什么？

- 接收操作者手工录入的真实消息，走 MI 防抖/RiskGuard；
- 通过正式 Integration API 调 SR 生成回复；
- 保留 SR 的用户/会话/记忆/业务状态；
- 在控制台展示事件、批次、生成结果、SR IDs、delivery 状态；
- 操作者人工复制发送，并在控制台点击确认；
- 本地已验证 10 用户 HTTP 联调、3 用户 dry-run、1 条真实 Mohamed 消息手工生成；
- OBSERVED 可只读看到当前打开聊天的新消息。

### 2. 还有哪些操作需要人工完成？

- 打开/切换聊天；
- 复制真实消息到「人工辅助」；
- 人工填写 thread/external ID；
- 审阅生成内容；
- 在 Messenger 人工发送；
- 手工点击交付确认；
- 断线、登录失效、多对象列表的人工检查。

### 3. 距离“一个账号自动回复多个聊天对象”还缺什么？

1. 官方消息列表/webhook 来源（当前只有单页只读 DOM）；
2. 自动从 OBSERVED 到业务队列的可信 bridge；
3. 外部用户身份验证与 thread 归属（当前手工）；
4. 持久化 clientRequestId/outbox 与自动对账；
5. 授权发送适配器与可信回执；
6. 发送配额、停联/版本发送前复核、取消/接管；
7. 修复观察器切页归属错误；
8. 官方 Page/收件箱/发送权限。

### 4. 哪些功能已经存在，不需要重新开发？

- SR 用户/会话管理、Persona/Prompt、长短期记忆、业务状态；
- MI 防抖、批次、按会话并发/串行、RiskGuard、停联生成侧拦截；
- SR Integration 五接口、token/account、幂等、request hash、delivery 状态；
- 未确认历史隔离、长期摘要过滤、邀请状态确认后更新；
- 本地控制台、开始/停止脚本、故障/契约测试。

### 5. 当前最应该优先完成哪个任务？

**P0-1：先修 MI 观察器的会话归属/正文解析。**  
原因：这是所有后续真实来源的基础；当前已实测 Mohamed 消息落 Andre 会话，若不先修，自动接入会把消息交给错误用户。  
紧随其后是 **P0-3 持久化对账** 和 **P0-2 可信交付门禁**。

### 6. 哪些功能受外部平台授权限制？

- 整个消息列表/未读/历史读取；
- 其他聊天对象的自动发现；
- 官方 Page/Webhook 入站；
- Messenger 自动发送及发送回执；
- 平台发送配额/账号风控的官方依据。

当前仅个人账号 + BitBrowser 只读页面，**没有官方 Page/收件箱/发送授权**，上述自动能力全部 **BLOCKED**。

---

## 14. 证据索引

| 证据 | 位置 |
|---|---|
| P07 10 用户真实 HTTP | `output/p07_02_http.json` |
| P07 响应丢失/SR 重启 | `output/p07_04_response_loss.json`、`output/p07_04_restart.json` |
| P08 3 用户 dry-run | `output/p08_01_demo.json`、`output/p08_01_smoke.json` |
| P08 真实 Mohamed 手工生成 | `output/p08_01_mohamed_generated.json` |
| 控制台模拟截图 | `output/p08_01_console.png`、`output/p08_01_mohamed_reply.png` |
| SR A6 Integration 测试 | `backend-java/src/test/java/com/smartdialogue/a6/A6IntegrationApiTest.java` |
| MI 契约/并发/重启 | `tests/test_p06_contract.py`、`tests/test_p06_acceptance.py`、`tests/test_p05_01_workflow.py` |
| 当前回归 | Java 397；Python 112（原 505 保留，新增 4 项来源/解析测试） |

> 本文只审计，不修改代码。所有 OBSERVED/MOCK/local 结果都不等同于真实平台发送或真实自动入站。
