# 消息工作台 ↔ 智能回复系统装配

## 链路

```text
消息工作台「系统装配」
→ MI 后端代理
→ SR Integration Profile API
→ SR 校验 Persona / Business / Channel
→ 新会话使用 Profile
→ 已有会话显式应用
```

浏览器不接触 SR Integration Token。

## SR 新增

- `integration_profile` 表；
- `GET /api/v1/integration/options`
- `GET /api/v1/integration/profile`
- `PUT /api/v1/integration/profile`
- `POST /api/v1/integration/profile/apply-to-conversation`
- `POST /api/v1/integration/channels`

保存 Profile 时校验：

- Persona 与 Prompt Version 属于当前 operator 且 ACTIVE；
- Business Version ACTIVE；
- Channel 属于当前 operator；
- Channel 已关联该业务；
- 业务必须有承接渠道。

## MI 新增

- 代理 SR 的 Options / Profile / Apply / Channel 接口；
- 工作台左侧新增「系统装配」；
- 可选择人设、业务、渠道；
- 可创建首个承接渠道并自动关联业务；
- 可将当前装配应用到当前会话。

## 当前装配结果

```text
accountKey: p07-account
persona: 41795 / 42190 阿杰（摄影师）
business: 577 / 636 司法考试课程
channel: 18582 工作台测试承接渠道
```

已应用会话：

```text
45169 Mohamed    → persona 41795, business 636, channel 18582
45172 Marwan     → persona 41795, business 636, channel 18582
45173 Andre      → persona 41795, business 636, channel 18582
```

## 截图

`output/v5_setup_business_1440.png`

## 验证

```text
Java:   398 tests, 0 failures, 0 errors
Python: 135 tests OK
前端:   build PASS
```

测试覆盖 Profile 保存、读取和 Options 读取。

没有新增真实平台发送。

## 工作台自助创建

系统装配页支持：

- 新建博主人设（名称、昵称、背景、风格、边界、渠道策略）；
- 新建业务（业务名、版本展示名、卖点、已确认事实、禁止声明、承接目的）；
- 新建首个承接渠道并关联业务；
- 选择现有 Persona / Business / Channel；
- 应用到当前 SR 会话。

截图：`output/v5_setup_create_1440.png`

## 装配与自动回复对应

工作台「当前生效装配」下方新增「当前会话实际生效」：

```text
Persona
Business
Channel
与装配一致 / 尚未应用当前装配
```

数据直接读取 SR `conversation`：

```text
GET /api/v1/integration/conversation-config
```

自动回复读取的正是同一组字段：

```text
persona_id
prompt_version
business_version_id
channel_ids
```

因此装配页、当前会话和自动回复使用的是同一份 SR 配置，不再有工作台单独维护的第二套状态。

截图：`output/v5_setup_effective_1440.png`

## 统一到真实 SR 实例

发现两个界面连的不是同一个后端：

```text
消息工作台 5174 → MI → SR 8082 测试库
智能对话测试台 5173 → SR 8080 真实库
```

已切换 MI：

```text
P05_INTEGRATION_BASE_URL=http://127.0.0.1:8080
```

现在工作台装配读取的是与智能对话测试台相同的 SR 8080：

```text
Persona: 13 / 14  FCFZ-01
Business: 1 / 1   司法考试课程
Channel: 18       统一承接账号
```

注意：渠道 18 仍是演示占位，正式使用前必须替换为真实承接账号。

截图：`output/v5_setup_real_sr_1440.png`

旧 MI 会话与 reply 来自 8082 测试库，不会自动映射到 8080；新 inbound 会创建 8080 的新集成会话。
