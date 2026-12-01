# V2.0 方案审查与工作量拆分建议

> 审查对象：`智能对话平台与消息接入工作台：统一入口与服务解耦实施方案 V2.0`
> 结论：方向正确，但**不建议作为一个整体项目直接开工**。需要拆成 4 个可独立验收的工程波次。

---

# 1. 总体审查结论

V2.0 的架构方向是正确的：

- 统一前端；
- SR / MI 独立后端；
- BFF 访问层；
- 数据不共享；
- 发送事实与交付事实分离；
- Canonical Thread + Alias；
- 迁移不做双写。

但 V2.0 目前是：

```text
一个架构愿景
+
七个大型项目
+
若干数据库迁移
+
一次安全体系补建
+
一次前端全量迁移
```

整体工作量过大，且不同部分风险差异很大。

建议拆成：

```text
P0  安全与访问边界
P1  会话身份统一
P2  发送一致性
P3  统一产品入口
```

这四个工程可以分别排期、分别验收、分别回滚。

---

# 2. 审查发现的问题

## 2.1 最高优先级：当前 SR 并没有真正的登录体系

V2.0 写的是“复用 SR Operator 身份体系”。

实际代码中：

```text
app.operator-id = ${OPERATOR_ID:1}
```

SR 管理接口目前没有登录、Session、密码或 RBAC。

这意味着：

- “统一登录”不是接入现有能力，而是**新建身份认证体系**；
- 如果只给前端加 BFF 登录，但 SR 8080 仍然暴露无鉴权管理接口，仍然可以绕过 BFF；
- MI 8101 也同样是本地接口。

### 审查意见

M1 必须拆成两个部分：

```text
M1A  网络访问边界与直接端口收口
M1B  登录 / Session / Operator 上下文
```

只做 M1B 不做 M1A，安全收益不成立。

### 必须补充的任务

- SR、MI 只监听回环地址或仅内网可达；
- BFF 是唯一对外入口；
- 禁止直接访问 8080/8101；
- 开发环境允许直连时必须显式配置；
- 所有管理接口必须验证服务身份。

---

## 2.2 发送状态重命名风险过高

V2.0 建议：

```text
PENDING_SEND → QUEUED / PENDING_APPROVAL
SENT_UNVERIFIED → SENT / UNKNOWN
DRY_RUN → execution_mode
```

这些状态已经被以下位置依赖：

- MI API；
- 工作台 UI；
- 诊断中心；
- 测试；
- 历史数据；
- 现有 SR delivery 调用。

直接在 M3 重命名会同时影响前后端和历史记录。

### 审查意见

M3 不应先重命名枚举，而应先补：

```text
execution_mode
delivery_sync_status
attempt_id
```

旧状态保留读兼容。

等新链路稳定后，再通过一次兼容迁移重命名。

### 建议

- `SENT_UNVERIFIED` 暂时保留；
- 新增 `delivery_sync_status`，不要立刻改变 `send_status` 语义；
- 先做 Outbox，再做状态收敛。

---

## 2.3 Outbox 设计与当前规模不匹配

V2.0 设计了：

```text
workflow_send_attempt
workflow_delivery_outbox
DeliveryIdempotencyService
DeliveryEvidenceService
Reconcile Worker
Fencing Token
```

方向合理，但第一版全部实现过重。

当前 MI 是：

- 单 SQLite；
- 单浏览器 Profile；
- 单执行器；
- 已有 `CLAIMED` 原子领取；
- 已有队列暂停和人工恢复。

第一版不需要完整的多 Worker/Fencing 体系。

### 审查意见

拆成两步：

**M3A 最小交付对账**

- 保留 `workflow_reply` 作为发送任务；
- 增加 `workflow_delivery_outbox`；
- 增加单个对账 Worker；
- 增加幂等键；
- 不做多 Worker。

**M3B 发送历史与多 Worker**

- 增加 `workflow_send_attempt`；
- 增加 Fencing Token；
- 增加租约和故障恢复；
- 仅在实际扩容前实施。

---

## 2.4 BFF 独立服务与首期收益不匹配

V2.0 推荐独立 BFF，同时又允许“同仓库、独立进程”。

独立 BFF 本身是合理的，但首期同时做：

- 统一登录；
- 服务间认证；
- Snapshot；
- 缓存；
- 错误映射；
- TraceId；
- 权限；
- 前端迁移；

会变成另一个完整平台。

### 审查意见

拆成：

```text
BFF-A  路由和只读 Snapshot
BFF-B  登录与权限
BFF-C  写操作代理和审计
```

首期只做只读 BFF，写操作继续走旧入口。

---

## 2.5 环境隔离需要先盘点现有 accountKey 语义

V2.0 建议所有表都增加 `env`。

但当前 MI 的：

```text
event
workflow_event
workflow_queue_state
```

没有统一的 env/account 作用域，`workflow_queue_state` 还是单行结构。

这不只是加字段，而是查询模型和队列模型的改变。

### 审查意见

M1 先做：

- account/env 只读上下文；
- 队列 state 作用域评估；
- 单账号单环境 MVP。

多账号、多环境队列隔离放到后续波次。

---

## 2.6 Alias 表的唯一约束需进一步验证

V2.0 的 Alias 唯一键包含：

```text
env + account + platform + external_account_id + alias_type + normalized_alias_key
```

这比当前系统复杂。

当前实际只有：

```text
fb-thread-<id>
fb-thread:<id>
dom:<hash>
```

### 审查意见

MVP Alias 表只保留：

```text
env
account_key
platform
canonical_thread_id
alias_key
normalized_alias_key
verification_status
source
```

先证明：

```text
fb-thread:1139...
fb-thread-1139...
→ canonical fb:1139...
```

再扩展多账号和多平台。

不要为了未来平台提前引入无法验证的字段。

---

## 2.7 前端迁移范围过大

V2.0 的 M6 包含：

- 诊断；
- 收件箱；
- 装配；
- 测试平台；
- 发送审核；
- 队列；
- 人工接管；
- 浏览器发送。

这实际上是“重写整个产品”。

### 审查意见

第一期只做：

```text
统一 Shell
+ 只读收件箱
+ 只读诊断
+ 只读装配
+ 只读测试平台
```

写操作继续使用旧入口。

---

## 2.8 M0 交付物过重

8 份文档不是问题，但一次性冻结全部契约会拖慢项目。

建议压缩为：

```text
M0-A 领域/数据所有权
M0-B API 与状态矩阵
M0-C 安全与环境边界
```

其余文档在对应里程碑补充。

---

## 2.9 依赖关系表述有冲突

V2.0 说：

```text
M4 可以并行 M1
```

但 M4 的 Snapshot 和权限依赖 M2、M3 的数据契约。

### 审查意见

改为：

```text
BFF 路由骨架：可与 M1 并行
BFF Snapshot：依赖 M2/M3 字段冻结
BFF 写代理：依赖 M1 认证完成
```

---

## 2.10 测试计划需要风险分级

V2.0 测试矩阵很完整，但全部执行会把周期拉长。

建议按风险分级：

```text
P0：发送、身份、账号隔离、Outbox、幂等
P1：Alias、环境、权限
P2：UI、诊断、翻译
```

P0 不通过，不进入写迁移。

---

# 3. 建议的工程拆分

## 工程 P0：安全与访问边界

**目标**

统一入口的安全前提。

**范围**

- M0-A/B/C 契约；
- SR/MI 端口收口；
- BFF Session 骨架；
- Operator / Account / Env 上下文；
- 只读 BFF 路由；
- TraceId；
- 基础审计。

**不包含**

- Alias；
- Outbox；
- 前端全量迁移；
- 状态重命名。

**验收**

- 只能通过 BFF 访问业务服务；
- 未登录不可访问；
- 浏览器无内部 Token；
- test/prod 路由不能串。

**建议优先级：最高。**

---

## 工程 P1：Canonical ThreadId 与 Alias

**目标**

后端统一外部会话身份。

**范围**

- MI alias 表；
- 规范化；
- canonical resolver；
- 迁移 dry-run；
- 冲突报告；
- 后端会话分组 API；
- 前端停止自行 merge。

**不包含**

- SR Conversation 迁移；
- 多平台扩展；
- 前端大改。

**验收**

- 同一 thread 一个 canonical；
- 无把握的 alias 不合并；
- 发送目标正确；
- 迁移可重跑。

**可与 P0 后半段并行，但依赖 M0 的 ID 契约。**

---

## 工程 P2：发送一致性与交付对账

**目标**

浏览器发送与 SR 交付状态可恢复、可追溯。

**范围**

- `workflow_delivery_outbox`；
- SR delivery 幂等；
- 单 worker 对账；
- 发送证据持久化；
- 状态兼容层；
- 故障注入。

**不包含**

- 状态重命名；
- 多 Worker；
- Fencing Token；
- 多浏览器并行。

**验收**

- 发送成功但 SR 不可达 → 不重发；
- 重启恢复 Outbox；
- 重复请求幂等；
- UNKNOWN 不自动重发。

---

## 工程 P3：统一产品入口

**目标**

一个前端 Shell 和一个只读/写分级入口。

**范围**

- AppShell；
- 路由；
- 登录 UI；
- 只读 Snapshot；
- 只读页面迁移；
- 页面级写迁移（最后）。

**不包含**

- 一次性重写全部页面；
- 全量双写；
- 生产立即切换。

**验收**

- 一个入口；
- 一个登录态；
- 现有页面逐步可达；
- 高风险写操作仍在旧入口，直到 P1/P2 通过。

---

# 4. 建议波次与依赖

```text
Wave 0：M0 契约冻结 + 安全设计
Wave 1：P0 访问边界与最小 BFF
Wave 2：P1 Alias + P2 Outbox 并行
Wave 3：P3 统一 Shell + 只读页面（可提前）
Wave 4：写页面迁移
Wave 5：多账号/多环境 + 灰度切换
```

依赖：

```text
Wave 0
   ↓
Wave 1 (安全)
   ↓
Wave 2 (身份 + 发送)
   ↓
Wave 3 (只读统一产品)
   ↓
Wave 4 (写迁移)
   ↓
Wave 5 (多账号/生产切换)
```

Wave 3 的 UI Shell 可以在 Wave 2 期间做静态准备，但不能开放写操作。

---

# 5. 建议的 Minimum Viable Merge

如果必须尽快看到“合并”效果，第一版只做：

```text
统一登录入口（单 Operator）
+
BFF 只读 Snapshot
+
统一 AppShell
+
只读收件箱
+
只读诊断
+
只读测试平台
```

保留：

- 旧工作台写操作；
- 旧测试台写操作；
- 现有数据库；
- 现有发送队列。

这一版不修改：

- Alias 表；
- Outbox；
- 发送状态枚举；
- SR Conversation 结构；
- 浏览器发送流程。

它的价值是：

- 验证统一入口；
- 验证 BFF；
- 验证权限与环境；
- 验证设计系统。

它不能替代 P1/P2，但可以单独交付、单独回滚。

---

# 6. 建议缩减的内容

建议从首期移除或延后：

- 多租户 / 多账号复杂 RBAC；
- 多平台 Alias；
- `workflow_send_attempt` 完整历史；
- 多 Worker / Fencing Token；
- 生产环境全量切换；
- 旧入口下线；
- SR 与 MI 数据迁移合并；
- 全量页面重写；
- 复杂的分布式监控平台。

---

# 7. 建议保留不可妥协的内容

这些不能为了缩短工期删除：

- 不跨库访问；
- 不双写；
- 发送证据持久化；
- UNKNOWN 不自动重发；
- 测试/生产隔离；
- 登录后才能访问；
- 内部 Token 不下发浏览器；
- Alias 不按姓名/内容自动合并；
- 高风险操作可回滚。

---

# 8. 建议批准范围

不建议一次批准 V2.0 全部 M0-M7。

建议先批准：

```text
M0 契约盘点
M1 端口收口、登录、环境边界
M2 Alias 设计
M3 最小 Outbox 对账设计
```

暂不批准：

```text
生产状态枚举重命名
全量前端迁移
生产灰度切换
旧入口下线
```

---

# 9. 最终审查意见

V2.0 的架构方向可以接受，作为**目标蓝图**保留。

但不适合作为**单次项目实施**。

建议把它拆成四个可独立验收的工程：

```text
P0 安全与访问边界
P1 Canonical ThreadId
P2 发送一致性与交付对账
P3 统一产品入口
```

先做 P0，建立一个安全、可路由、可审计的统一访问边界；  
再并行推进 P1、P2；  
最后做 P3 的写页面迁移和生产切换。

这样每一步都能：

- 独立验收；
- 独立回滚；
- 不阻塞其他工程；
- 不要求一次性完成全量重构。
