# P08-MVP 最小消息回复链路验证报告

## 0. 结论

- **本地最小链路：PASS**
- **真实浏览器一键提交：代码已接入，等待一条修复后的新入站消息做现场点击验收**
- **未修改 SR**
- **未实际发送到 Messenger**
- **未产生 CONFIRMED**
- Java：**397 tests / 0 failures / 0 errors**
- Python：**118 tests / OK**

本轮只完成三项：

1. 修复当前聊天窗口的 conversationKey、正文、方向；
2. 控制台对已观察入站消息一键提交 SR，不再复制正文；
3. 回复展示在对应 conversationKey 下，保持 GENERATED。

---

## 1. 已完成代码

### 1.1 conversationKey / threadId

文件：`p05_03_browser.py`

- 新增 `thread_id_from_url()`；
- 状态增加 `threadId`；
- 每次 poll 读取当前页面 URL；
- URL 变化时：
  - 更新 `conversationKey` / `threadId` / pageTitle；
  - 删除旧 `window.__p05c`；
  - 重新建立 baseline，丢弃旧页面队列；
  - 记录 `browser_conversation_changed`。
- `RawMessage` 新增稳定外部标识：

```text
external_user_key = fb-thread:<threadId>
```

- 正文优先使用 aria 后缀，避免把聊天对象姓名当正文。

### 1.2 一键提交观察事件

文件：

- `p03_02b_standardize.py`
- `p03_03a_store.py`
- `p05_01_workflow.py`
- `p05_01_service.py`

新增：

```text
POST /api/v1/observed/{event_id}/submit
body: {"confirmedBy": "console_operator"}
```

行为：

- 从 SQLite 读取原 OBSERVED 事件；
- 校验 source=bitbrowser_dom、direction=inbound、state=OBSERVED；
- 使用原事件的正文、conversationKey、externalUserKey、sourceMessageId；
- 不向客户端要求正文；
- 生成 `observed_confirmed` 业务事件；
- 进入既有防抖、RiskGuard、Integration API；
- 幂等键 `observe:<event_id>`，重复点击返回 duplicate；
- 当前页面切换不影响已存储事件。

### 1.3 控制台

文件：`console/src/App.vue`

- OBSERVED inbound 事件详情增加：

```text
确认归属并提交 SR
```

- 不出现正文输入框；
- 点击后刷新并选中提升后的事件；
- 来源标签：`OBSERVED→SR`；
- 回复仍在同一 conversationKey 的会话下；
- 未收到可信发送结果时保持 `GENERATED`。

---

## 2. 本地夹具验证

本地夹具实际调用运行中的 SR Integration API：

```text
source: bitbrowser_dom（夹具）
→ observe
→ promote_observed
→ debounce
→ IntegrationReplyProvider
→ SR
→ reply
```

结果：

```text
observedEventId: evt_db1c3bfa5d6543ca8ddf9ab270850985
promotedEventId: evt_19a43a51efc04b2dba01c7e59782eeb9
duplicatePromotion: true
batchCount: 1
assistantMessageId: 175426
userId: 45429
conversationId: 45171
deliveryState: GENERATED
query same assistant: true
```

生成内容：

> 价格这块我这边没有确认信息，给不了具体数字，也不想随便报一个。报名流程我这边也没有可提供的说明。

没有发送，因此 delivery 保持 `GENERATED`。

记录：`output/p08_mvp_fixture.json`。

---

## 3. 当前浏览器验证

修复后重新连接当前 Mohamed 会话：

```text
connected: true
observerRunning: true
conversationKey: dom:21011c90e0f588c61e0a71da
threadId: 1139321938682572
```

旧事件曾错误使用：

```text
dom:9c664cd066138ebf15cef218
```

旧 key 是 Andre 会话，当前新 key 已按 Mohamed thread 生成。

> 由于修复后没有新的真实入站消息，现场还没有重复“浏览器消息 → 一键提交”的点击验收；本地夹具和 HTTP 端点测试已通过。

---

## 4. 现场真实验收

10:47，测试对象 **مروان ويوسف واروي احمد** 发送新消息：

```text
原始消息: 222
threadId: 2215240302421417
sourceMessageId: 100062636456802@msgr.7531549049732781311
OBSERVED event: evt_785fa2a942704952afba7444a5412421
```

通过控制台同一接口一键提交：

```text
observedEventId: evt_785fa2a942704952afba7444a5412421
promotedEventId: evt_3296bbb874a74523be83e0bdb8090f98
batch: batch_820b23b30ba54d0db7a71dba91c18f84
SR userId: 45430
conversationId: 45172
assistantMessageId: 175428
delivery: GENERATED
生成内容: 在的,有什么事吗?
```

同一条 observed event 再次提交：

```json
{"duplicate": true, "reason": "already_tracked", "state": "GENERATED"}
```

结果：

- 只形成一个批次；
- 只生成一条回复；
- 未发送；
- 未 CONFIRMED；
- 原 OBSERVED 事件仍保留；
- 提升事件与原事件共享同一 conversationKey。

截图：`output/p08_live_reply.png`。

---

## 5. 连续消息稳定性验证

11:21 对方连续发送 `333333` 和 `444`：

- 两条都捕获为 OBSERVED；
- sourceMessageId 不同；
- conversationKey 都是 `dom:2c057fd193100a309e27177d`；
- 一键提交后合并为一个批次；
- 只调用一次 SR；
- 生成 `这是在测我回不回消息吗`；
- assistant `175430`，user `45430`，conversation `45172`；
- delivery 保持 `GENERATED`；
- 重复提交返回 `already_tracked`，没有第二次调用。

记录：`output/p08_stability_check.json`、`output/p08_stability_check.md`。

---

## 6. 验收对照

| 验收项 | 当前结果 |
|---|---|
| 一个聊天对象发送一条测试消息 | PASS：مروان 发送 `222` |
| MI 获取正文及会话归属 | PASS：threadId 2215240302421417，正文 `222` |
| 无需重新录入正文 | PASS：使用原 observed 事件正文 |
| 成功调用 SR | PASS：assistant 175428 |
| 控制台展示对应回复 | PASS：`在的,有什么事吗?` |
| 不重复调用 | PASS：第二次提交 duplicate=true |
| 不跨会话污染 | 本地两会话夹具 PASS；现场单会话 |
| 未发送保持 GENERATED | PASS |

---

## 5. 当前限制

1. 旧 OBSERVED 事件没有 `external_user_key`，不能直接一键提交；需要修复后重新观察一条新消息。
2. 群聊/多人会话不适用；当前以一对一 thread 为单位。
3. threadId 是 MVP 稳定键，不等同于 Facebook 官方用户 ID。
4. 仍无真实发送适配器；控制台只能人工发送/确认。
5. 完整消息列表、自动触发、Outbox、生产级恢复不在本轮范围。
6. 未修改 SR 的 Prompt、Agent、记忆、用户管理。

---

## 6. 文件

- 浏览器上下文/正文：`p05_03_browser.py`
- 来源分类：`p03_02b_standardize.py`
- 事件存储：`p03_03a_store.py`
- 提升逻辑：`p05_01_workflow.py`
- API：`p05_01_service.py`
- 控制台：`console/src/App.vue`
- 验收夹具：`p08_mvp_fixture.py`
- 夹具结果：`output/p08_mvp_fixture.json`
- 测试：`tests/test_p08_mvp_observed.py`
