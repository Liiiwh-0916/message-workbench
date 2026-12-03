# 消息接入系统（Message Ingestion System）

消息接入、标准化、去重、防抖聚合、风控、发送队列和诊断工作台。通过 Integration API 连接智能对话平台 SR；SR、MI 仍为独立服务、独立数据库。

## 仓库边界

本仓库只包含 MI 消息接入工作台及其契约、测试和文档，不包含：
- SR 的 Spring Boot 后端；
- SR 的智能对话测试台前端；
- SR 的 AI / 翻译服务。

跨系统方案文档放在 `docs/unification/`，仅用于架构评审，不代表 SR 代码被合并进来。

## 当前状态

- Provider 默认由 `.env.example` 配置为 `INTEGRATION`，也可显式切回 `MOCK`。
- 真实平台自动发送受 `P05_AUTO_SEND_ENABLED`、发送审核和浏览器连接状态共同约束；默认关闭。
- SR 通过 Integration API 连接，不共享 SR 的 MySQL。
- 真实浏览器需要 BitBrowser/CDP 和独立 Profile；测试 Profile 不得连接生产账号。

## 快速启动

```bash
cd message-workbench
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
npm --prefix console ci
./start.sh
```

访问：

- 控制台：<http://127.0.0.1:5174/>
- API：<http://127.0.0.1:8101/>
- 健康检查：<http://127.0.0.1:8101/api/v1/health>

停止：

```bash
./stop.sh
```

测试：

```bash
./test.sh
```

`P05_PROVIDER=MOCK` 时可在没有 SR 的情况下做本地演示；正式联调使用 `INTEGRATION`。

## 手动启动

```bash
python3 -m uvicorn p05_01_service:app \
  --host 127.0.0.1 --port 8101

cd console
npm run dev
```

依赖通过 `requirements.txt` 安装到本地虚拟环境，不提交 `vendor/`。

前端依赖：

```bash
cd console
npm install --cache .npm-cache
npm run build
```

## 架构

```text
RawMessage
  → MessageEvent（标准化）
  → EventStore（去重 / SQLite）
  → IdentityMap
  → RiskGuard
  → ConversationGovernor（3s 静默 / 10s 最大等待 / 5 条上限）
  → ReplyProvider（默认 Mock）
  → WorkflowStore（状态 / 批次 / 回复 / 风控）
  → FastAPI + Vue3 控制台

真实浏览器（只读）
  → BrowserObserver
  → WorkflowEngine.observe
  → OBSERVED，不进入防抖 / Provider / AI
```

## 目录

| 路径 | 职责 |
|---|---|
| `p05_01_workflow.py` | WorkflowEngine、状态、SQLite 工作流持久化 |
| `p05_01_service.py` | FastAPI、后台调度器、Mock 模式 |
| `p05_03_browser.py` | BitBrowser/CDP 只读观察器 |
| `p05_reply_provider.py` | ReplyProvider / Mock / Http 适配 |
| `p04_02a_governance.py` | 会话缓冲、批量聚合、版本/单飞 |
| `p04_02b_risk_guard.py` | 预调用风控门禁 |
| `p03_02b_standardize.py` | RawMessage / MessageEvent / AIRequest |
| `p03_03a_store.py` | EventStore / identity / event SQLite |
| `console/` | Vue3 控制台 |
| `tests/` | Python 回归与夹具测试 |
| `docs/` | API、SQLite、模块职责 |
| `runtime/` | SQLite、PID、日志（运行时生成，不提交） |

## 文档

- [架构与模块职责](docs/architecture.md)
- [API 接口](docs/api.md)
- [SQLite 说明](docs/database.md)
- [P06-03 集成契约](integration-contract.md)
- [OpenAPI 契约](openapi.yaml)
- [智能回复系统接口适配需求](智能回复系统接口适配需求.md)

## 安全边界

- 不执行平台自动发送。
- 真实观察事件只写 `OBSERVED`，不进入回复业务。
- HTTP Provider 在无明确官方窗口/权限时会被 RiskGuard 拦截。
- Mock 结果只代表“已生成”，不代表平台已发送。
- 不共享智能回复系统数据库。

## 当前限制

- 真实独立入站尚未验收。
- 外部 API 交付一致性（P04-02B P0）仍属于集成阶段。
- 真实浏览器页面关闭后需要人工重新打开再连接。

## 发送队列进度

工作台顶部「队列」入口会打开只读抽屉，展示：

- 当前发送中的消息；
- 排队顺序和位置；
- 待审核、待确认/异常数量；
- 下一条随机等待倒计时；
- 每条回复从生成、审核、发送到确认的阶段。

接口：`GET /api/v1/send-queue/items`。

## 多会话人工批量录入

在「会话」列表右上角点击批量录入按钮，可勾选多个真实会话，同时写入同一条人工消息。

- 默认开启“测试期间开启发送审核”，避免测试消息自动发送；
- 每条消息仍使用对应会话的 Thread / External User ID；
- 运行结果显示每个目标的接收状态和请求耗时；
- 工作流未启动时消息只进入缓冲区；
- 测试结束后需要在顶部恢复原来的发送审核设置。

## 批量录入与并发测试

在「诊断中心 → 更多 → 批量录入」中可配置：

- 消息数量；
- 并发 HTTP 请求数；
- 测试会话数；
- 请求间隔；
- 消息前缀。

批量消息写入 `console_lab` 测试会话，使用 `batchMode: true`，不会进入真实收件箱，也不会自动发送。面板展示成功、失败、重复、吞吐和 P50/P95 请求延迟。

并发数只代表 HTTP 写入压力；批次处理和 AI 生成仍由工作流异步执行。工作流停止时，消息只会进入缓冲区。

## 验收与压力测试

```bash
python3 p06_stress.py   # 10/50/100、多会话、并发重复、停止、STALE、故障
python3 p06_audit.py    # 100 条事件/批次/回复关联审计
./test.sh                                  # 96 项测试 + stress/audit + 前端构建
```

## 与智能回复系统联调

默认 `.env.example` 使用 Integration Provider；本地 Mock：

```bash
P05_PROVIDER=INTEGRATION \
P05_INTEGRATION_BASE_URL=http://127.0.0.1:8080 \
P05_INTEGRATION_TOKEN=... \
P05_INTEGRATION_ACCOUNT_KEY=... \
./start.sh
```

正式契约见 `integration-contract.md` / `openapi.yaml`。

真实平台发送必须经过审核、队列、目标 Thread 和浏览器 Profile 校验；测试环境不得连接生产 Profile。

## 人工辅助入口（P08-01）

控制台左侧「人工辅助」页签与 SYNTHETIC 测试区分：

- `POST /api/v1/manual/messages`：操作者录入已获同意的真实消息；
- `POST /api/v1/manual/delivery`：操作者在 Messenger 人工发送成功后确认 SR 交付；
- 来源标记为 `manual_assisted` / `operator_verified`；
- 不会自动读取消息列表，也不会向平台发送；
- 只有显式人工确认才更新 SR delivery_state。

当前账号只有一个人工可见聊天对象，因此 3 个真实测试用户的业务闭环等待参与者与授权，不应使用合成事件冒充。

## 发送随机间隔

自动发送队列是串行的，并且在两次发送之间加入随机等待：

```text
P05_SEND_JITTER_ENABLED=true
P05_SEND_JITTER_MIN_SECONDS=5
P05_SEND_JITTER_MAX_SECONDS=10
```

随机间隔发生在一次发送尝试完成后、下一次队列领取之前。等待期间调度器仍会处理入库和 AI 生成。

关闭：`P05_SEND_JITTER_ENABLED=false`，或将最小/最大间隔都设为 `0`。
