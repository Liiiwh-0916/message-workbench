# 工作台按需翻译

## 链路

```text
消息气泡“译”
→ MI 后端 /api/v1/integration/translate
→ SR Integration Translation API
→ 既有 MessageService.getZhReference()
→ 既有 TranslateClient / zh_reference 缓存
→ DeepSeek 模型
```

工作台没有新增翻译 prompt，也没有直接调用模型。

## 两种路径

1. 有 SR messageId：调用 SR `zh-reference`，复用 `message.zh_reference` 缓存。
2. 历史消息没有 messageId：调用 SR 文本翻译兜底，仍复用现有 TranslateClient 和翻译 prompt。

## 消息 ID

- MI `workflow_reply` 新增 `sr_user_message_id`；
- 用户消息使用 `sr_user_message_id`；
- AI 回复使用已有 `assistant_message_id`；
- 没有映射的旧消息走文本兜底。

## UI

- 每条消息有独立「译」按钮；
- 默认不翻译；
- 点击后原文下方显示「中文参考」；
- 再次点击收起；
- 原文始终保留；
- 单条消息独立 loading / error；
- 前端按消息缓存，SR 侧按 messageId 缓存；
- 不触发发送、确认或消息状态修改。

截图：`output/v9_translation_thai_1440.png`

## 验证

- 泰语消息实际翻译成功；
- 第二次打开同一条 AI 回复显示「已缓存」；
- 翻译请求按需触发，不在刷新时批量翻译；
- 无 SR 翻译接口时不影响消息发送。

```text
Java:   398 tests, 0 failures, 0 errors
Python: 135 tests OK
前端:   build PASS
```
