# 消息工作台 V4：全局布局与框体重构

## 1. 组件拆分

- `src/components/AppShell.vue`
- `src/components/Sidebar.vue`
- `src/components/ConversationList.vue`
- `src/components/ChatPanel.vue`
- `src/components/ReplyComposer.vue`
- `src/components/ConversationDetail.vue`
- `src/components/DiagnosticsLayout.vue`
- `src/lib/status.js`

`App.vue` 只保留数据加载、筛选、动作编排和状态传递。

## 2. 全局框体

- 根容器使用 `100dvh`。
- AppShell 采用横向 flex：56px 功能导航 + 剩余工作区。
- 顶部工具栏 60px。
- 内容区 `flex: 1; min-height: 0; overflow: hidden`。
- 页面无整体滚动：实测 `document.documentElement.scrollHeight === innerHeight`。
- 会话列表、聊天区、详情栏、诊断面板全部独立滚动。

## 3. 消息工作台

- 会话列表固定 320px。
- 聊天区占据所有剩余宽度，不再有居中狭窄容器。
- 详情栏打开后新增 320px 列，不悬浮覆盖聊天区。
- 聊天时间线左右 32–48px 间距。
- 气泡最大 520px / 聊天区 65%。
- 聊天头、消息时间线、底部回复区属于同一个连续聊天容器。
- 已确认交付的回复不再出现在草稿区；可归入历史记录。
- 未确认/未知状态继续保留安全限制，不自动重发。

## 4. 回复操作区

底部统一区域现在同时承载：

- AI 草稿内容和状态；
- 录入消息辅助按钮；
- 主操作按钮；
- 生成中状态；
- 无任务时的简洁状态。

不再使用悬浮式草稿卡片。

## 5. 诊断中心

- 全高度布局：顶部标题 + 分类导航，下方填满剩余高度。
- 分类：事件、批次、交付、风控、日志。
- 左栏 280px；中间自适应 JSON；右栏 320px。
- 三个面板实测等高（1920: 871px；1440: 691px；1280: 591px）。
- JSON 支持紧凑/格式化、复制、独立滚动和语法高亮。
- 处理链路与关联日志在右栏。
- 合成测试移入独立弹窗。

## 6. 尺寸基准

- 主标题 20px。
- 页面标题 18px。
- 会话名称 16px。
- 正文 15px。
- 按钮 14px。
- 辅助说明 13px。
- 时间戳 12px。
- 按钮高度 35px。
- 面板间距 16px，内部 8/16px。

## 7. 实际浏览器验证

| 宽度 | rail | 会话列 | 聊天区 | 诊断左/右 | 诊断面板高 |
|---|---:|---:|---:|---:|---:|
| 1920 | 56 | 320 | 1544 | 280 / 320 | 871 |
| 1440 | 56 | 320 | 1064 | 280 / 320 | 691 |
| 1280 | 56 | 320 | 904 | 280 / 320 | 591 |

其他验证：

- 详情栏打开宽度 320；聊天区从 1544 变为 1224。
- 会话切换 Andre ↔ Mohamed：消息和草稿同步更新。
- 已交付会话：草稿区收起，显示“当前无待处理任务”。
- UNKNOWN 状态：只显示“核实发送记录”，不重发。
- 聊天滚动到顶部后等待刷新：`scrollTop` 保持 0。
- 页面整体滚动高度等于视口高度。
- 合成测试弹窗可打开。
- 无后端接口和交付语义修改。

## 8. 截图

### 业务工作台

- `output/v4_workbench_1920.png`
- `output/v4_workbench_1440.png`
- `output/v4_workbench_1280.png`

### 诊断中心

- `output/v4_diagnostics_1920.png`
- `output/v4_diagnostics_1440.png`
- `output/v4_diagnostics_1280.png`

### 详情与已交付

- `output/v4_details_1920.png`
- `output/v4_delivered_1920.png`

## 9. 验证

```text
前端 build PASS
Python 129 tests OK
Java 397 tests, 0 failures, 0 errors
```

## 10. 发送前异常的历史对账入口

新增受控接口：

```text
POST /api/v1/replies/{reply_id}/mark-not-sent
```

只允许释放证据为：

```text
reason = SEND_EXCEPTION
error = TypeError: 'str' object is not callable
```

对账后：

```text
send_status: UNKNOWN → FAILED
sent_at: null
delivery_state: 保持 GENERATED
send_evidence_json.reason: PRE_SEND_EXCEPTION
```

不会把任何记录标记为 `CONFIRMED`，也不会自动重发。

UI 在 UNKNOWN 状态下显示：

```text
已确认未发送
```

打开弹窗后必须勾选“我已在目标聊天中确认没有这条消息”，并可在缺少目标时填写 Thread ID。

截图：`output/v4_release_unknown.png`

## 11. 发送审核开关

顶部工具栏新增「发送审核」开关，默认关闭。

关闭（默认）：

```text
生成回复 → 加入发送队列 → 串行发送
```

打开：

```text
生成回复 → 提交发送审核 → PENDING_APPROVAL
→ 操作者审核通过 → QUEUED → 串行发送
→ 或退回 → FAILED
```

接口：

```text
POST /api/v1/settings/send-approval
POST /api/v1/replies/{reply_id}/approve
POST /api/v1/replies/{reply_id}/reject
```

审核状态在 SQLite 中持久化，重启不会丢失。

截图：`output/v4_send_approval_on_1280.png`

## 12. Thread 别名合并

人工录入 key 与浏览器观察 key 可能指向同一 Facebook thread：

```text
fb-thread-1139321938682572
fb-thread:1139321938682572
dom:21011c90e0f588c61e0a71da
```

现在前端按 threadId 合并会话视图：

- 保留有姓名的 canonical key；
- 列表只显示一个 Mohamed Omar；
- inbound 与 outbound 合并到同一时间线；
- 不删除底层事件或回复；
- 发送仍使用各自的 batch/reply 记录。

截图：`output/v4_merged_mohamed.png`
