# P07-01 API 请求响应样例

Base：`http://127.0.0.1:8080/api/v1/integration`

## Health

```bash
curl http://127.0.0.1:8080/api/v1/integration/health
```

```json
{"status":"ok","service":"smart-reply","version":"1.0","time":"2026-11-25T08:00:00Z"}
```

## 身份绑定

```bash
curl -X POST http://127.0.0.1:8080/api/v1/integration/identity-bindings \
 -H 'Content-Type: application/json' \
 -H 'X-Integration-Token: test-token' \
 -d '{"accountKey":"test-account","externalUserId":"ext-a","displayName":"外部A","clientBindingId":"bind-a"}'
```

```json
{"bindingId":1,"externalUserId":"ext-a","userId":1001,"confidence":"CONFIRMED","created":true,"traceId":"trace_..."}
```

## 提交消息（EXTERNAL）

```bash
curl -X POST http://127.0.0.1:8080/api/v1/integration/messages \
 -H 'Content-Type: application/json' \
 -d '{"accountKey":"test-account","threadKey":"thread-a","externalUserId":"ext-a","clientRequestId":"req-1","batchId":"batch-1","eventIds":["evt-1","evt-2"],"content":"第一条\n第二条","deliveryMode":"EXTERNAL"}'
```

```json
{
  "traceId":"trace_...","clientRequestId":"req-1","userId":"1001","conversationId":"2001",
  "userMessageId":"9001","assistantMessageId":"9002","action":"CHAT","content":"回复文本",
  "generationStatus":"COMPLETED","deliveryState":"GENERATED","retryable":false,"latencyMs":12,
  "errorCode":null
}
```

同一请求重复提交返回相同 `userMessageId` / `assistantMessageId`，不重复调用模型；内容不同返回 `409 IDEMPOTENCY_CONFLICT`。

## 查询

```bash
curl 'http://127.0.0.1:8080/api/v1/integration/messages/by-client-request-id/req-1' \
 -H 'X-Integration-Token: test-token'
```

## 确认交付

```bash
curl -X POST http://127.0.0.1:8080/api/v1/integration/messages/9002/delivery \
 -H 'Content-Type: application/json' \
 -H 'X-Integration-Token: test-token' \
 -d '{"deliveryState":"CONFIRMED","reason":"platform_send_confirmed","generationAttempt":1,"userId":"1001","conversationId":"2001"}'
```

```json
{"assistantMessageId":"9002","deliveryState":"CONFIRMED","deliveredAt":"2026-11-25T08:00:02","reason":"platform_send_confirmed"}
```

`userId` / `conversationId` 为可选归属校验字段；提供错误值返回 403。

## 错误

```json
{"code":"IDEMPOTENCY_CONFLICT","message":"相同 clientRequestId 内容不一致","traceId":"trace_...","retryable":false,"data":null}
```
