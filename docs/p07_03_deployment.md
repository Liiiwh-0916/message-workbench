# P07-03 部署与运行说明

## 1. 系统

```text
MI（消息接入）        : http://127.0.0.1:8101
MI 控制台             : http://127.0.0.1:5174
SR（智能回复）        : http://127.0.0.1:8082
AI Service（内部）    : http://127.0.0.1:8000
```

生产部署时 SR 使用正式端口/数据库；MI 通过 Integration API 连接，不共享数据库。

## 2. SR 必要环境

```bash
INTEGRATION_API_TOKEN=<secret>
INTEGRATION_ALLOWED_ACCOUNT_KEYS=<accountA,accountB>
INTEGRATION_DEFAULT_PERSONA_ID=<active persona id>
INTEGRATION_DEFAULT_PROMPT_VERSION=<active version id>
INTERNAL_API_TOKEN=<AI service token>
PYTHON_SERVICE_BASE_URL=http://127.0.0.1:8000
```

- Token 不能为空；业务接口缺失/错误 token 返回 401。
- `X-Account-Key` 必填，且必须等于请求账号。
- 默认 persona 必须显式配置；未配置时 thread 创建失败。
- 交付确认必须携带 `userId`、`conversationId` 与 `generationAttempt`。

## 3. MI 切到正式 Integration Provider

```bash
P05_PROVIDER=INTEGRATION
P05_INTEGRATION_BASE_URL=http://127.0.0.1:8082
P05_INTEGRATION_TOKEN=<secret>
P05_INTEGRATION_ACCOUNT_KEY=<account>
P05_INTEGRATION_TIMEOUT_SECONDS=30
```

启动：

```bash
cd '/Users/apple/Downloads/自动化回复工作流'
./start.sh
```

停止：

```bash
./stop.sh
```

测试：

```bash
./test.sh
```

## 4. 数据库

- MI：独立 SQLite `runtime/p05_workflow.sqlite3`。
- SR：独立 MySQL；迁移见 `docs/p07_migration.md`。
- 不共享表。

## 5. 运行边界

- 默认 Mock Provider，不允许未授权平台发送。
- 真实平台自动发送保持禁用。
- 真实收件箱来源尚未实现；不要用合成事件冒充真实入站。
- 交付确认必须来自可信发送结果；测试环境才可使用模拟确认。

## 6. 故障处理

- MI Provider 超时/不可达：记录 `UNKNOWN`，不换新 clientRequestId。
- SR 查询：按原 clientRequestId 对账。
- 交付 UNKNOWN：暂停重发，人工核对。
- PROCESSING 重启：标记 UNKNOWN，不自动重放。
- 重复确认：幂等。
