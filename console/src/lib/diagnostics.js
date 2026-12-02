export const eventStateText = {
  OBSERVED: '已观察', BUFFERING: '等待防抖', PROCESSING: '生成中', GENERATED: '已生成',
  SUPPRESSED: '已抑制', STALE: '已过期', UNKNOWN: '结果未知', FAILED: '失败', HANDOFF: '人工接管',
}
export const sendStateText = {
  QUEUED: '已入队', CLAIMED: '队列处理中', PENDING_SEND: '发送中', SENDING: '发送中',
  SENT_UNVERIFIED: '已发送待确认', UNKNOWN: '发送结果未知', FAILED: '发送失败',
  DRY_RUN: '未发送', PENDING_APPROVAL: '待审核',
}
export const deliveryStateText = {
  GENERATED: '已生成未交付', CONFIRMED: '已交付', SUPPRESSED: '已抑制', UNKNOWN: '交付结果未知',
}
export const sourceText = {
  bitbrowser_dom: '浏览器观察', manual_assisted: '人工录入', observed_confirmed: '操作者确认',
  synthetic: '合成测试',
  synthetic_batch: '批量合成测试',
}

const logKindMap = {
  observation_duplicate: ['重复观察', '同一消息已经在基线中存在，本次没有重复进入处理'],
  browser_observed: ['观察到新消息', '浏览器观察到一条新消息并写入事件'],
  browser_settle_uncertain: ['页面尚未稳定', '消息区域仍在变化，暂不提交以避免重复观察'],
  browser_conversation_changed: ['切换了聊天对象', '浏览器当前会话发生变化，观察基线随之重置'],
  browser_rebaselined: ['重建观察基线', '重新读取当前页面消息作为新的观察基线'],
  browser_connected: ['浏览器已连接', '观察器已连接到当前聊天页面'],
  browser_stopped: ['浏览器已断开', '观察器停止，不再读取新消息'],
  event_buffered: ['进入防抖', '消息进入防抖队列，等待下一次批次处理'],
  event_duplicate: ['事件重复', '相同事件已存在，本次没有重复保存'],
  event_suppressed: ['事件未进入生成', '消息被准入或风控规则拦截'],
  risk_blocked: ['风控拦截', '风险规则阻止了这条消息进入自动回复'],
  manual_message_entered: ['人工录入消息', '操作者录入了一条真实消息'],
  observed_promoted: ['确认观察消息', '操作者确认了消息归属并提交处理'],
  batch_processing: ['开始批次处理', '防抖结束，开始调用智能回复'],
  batch_completed: ['批次处理完成', '智能回复已返回并写入结果'],
  reply_queued: ['回复已入队', '回复进入串行发送队列'],
  reply_auto_enqueued: ['自动入队', '自动发送已开启，生成后自动进入发送队列'],
  reply_send: ['发送结果', '记录浏览器发送的最终结果'],
  reply_approved: ['审核通过', '操作者审核通过，回复进入发送队列'],
  reply_rejected: ['审核退回', '操作者退回了这条回复'],
  reply_pending_approval: ['等待发送审核', '回复已生成，等待操作者审核'],
  reply_marked_not_sent: ['标记为未发送', '操作者确认消息没有发出，解除未知状态'],
  send_queue_paused: ['队列暂停', '发送结果异常，队列停止继续处理'],
  send_queue_resumed: ['队列恢复', '操作者恢复了发送队列'],
  send_approval_changed: ['修改发送审核', '发送审核策略已变更'],
  manual_delivery_confirmed: ['人工确认交付', '操作者在控制台确认了交付状态'],
  experiment_started: ['工作流启动', '工作流引擎和调度器已启动'],
  experiment_stopped: ['工作流停止', '工作流引擎、调度器和观察器已停止'],
}
const reasonMap = {
  INGESTED: '已进入系统', DEBOUNCE: '等待防抖', GENERATING: '正在生成',
  NOT_ELIGIBLE: '不符合自动回复条件', RISK_BLOCKED: '风控规则拦截',
  READY_ONLY_BROWSER: '仅做浏览器观察，不进入自动回复', INTERNAL_ERROR: '内部处理异常',
  RECOVERED_IN_FLIGHT: '服务重启时发现仍在处理', STOPPED: '工作流已停止',
  BROWSER_NOT_CONNECTED: '浏览器未连接', DELIVERY_NOT_CONFIRMED: '交付状态尚未确认',
  THREAD_MISMATCH: '目标会话与当前页面不一致', SEND_EXCEPTION: '发送过程异常',
  OUTBOUND_BUBBLE_FOUND: '已检测到发出的消息气泡', BROWSER_DOM_VERIFIED: '浏览器 DOM 已验证',
  OPERATOR_REJECTED: '操作者已退回', PRE_SEND_EXCEPTION: '发送前异常，消息未发出',
  ALLOWED: '允许进入处理', console_stop: '控制台停止', operator_rejected: '操作者退回',
  READ_ONLY_BROWSER: '只读浏览器观察', OK: '成功', NORMAL: '正常', DUPLICATE: '重复记录',
}
const providerMap = { OK: '成功', ERROR: '失败', TIMEOUT: '超时', SILENT: '静默' }
const confidenceMap = { low: '低置信度', medium: '中置信度', high: '高置信度', operator_verified: '操作者确认' }
const actionMap = { CHAT: '聊天', INVITE: '邀请', SILENT: '静默' }
const dedupeMap = { source_message_id: '按来源消息 ID 去重', content_hash: '按内容哈希去重' }
export function logLabel(kind) { return logKindMap[kind]?.[0] || '技术事件' }
export function logDescription(log) {
  const known = logKindMap[log?.kind]
  const reason = reasonMap[log?.reason] || reasonMap[log?.mode]
  return reason || known?.[1] || '技术日志，详情见开发者工具'
}
export function rawLogKind(log) { return log?.kind || '' }
export function reasonText(reason) { return reasonMap[reason] || reason || '—' }
export function providerText(value) { return providerMap[value] || value || '—' }
export function confidenceText(value) { return confidenceMap[value] || value || '—' }
export function actionText(value) { return actionMap[value] || value || '聊天' }
export function dedupeText(value) { return dedupeMap[value] || value || '—' }
export function riskReasonText(value) { return reasonMap[value] || (value === 'ALLOWED' ? '允许进入处理' : value) || '—' }

export function sourceLabel(source) { return sourceText[source] || source || '未知来源' }
export function stateLabel(state) { return eventStateText[state] || state || '未知' }
export function sendLabel(status) { return sendStateText[status] || status || '未发起' }
export function deliveryLabel(status) { return deliveryStateText[status] || status || '未交付' }

export function batchForEvent(event, batches) {
  if (!event?.batch_id) return null
  return batches.find((b) => b.batch_id === event.batch_id) || null
}
export function replyForEvent(event, batches, replies) {
  if (!event) return null
  if (event.reply_id) {
    const direct = replies.find((r) => r.reply_id === event.reply_id)
    if (direct) return direct
  }
  const batch = batchForEvent(event, batches)
  return batch ? replies.find((r) => r.batch_id === batch.batch_id) || null : null
}
export function riskForEvent(event, risks) {
  return risks.filter((r) => r.event_id === event?.event_id)
}

export function sendFailureReason(reply) {
  try {
    const evidence = JSON.parse(reply?.send_evidence_json || '{}')
    return evidence.reason ? reasonText(evidence.reason) : '浏览器发送失败。'
  } catch { return '浏览器发送失败。' }
}

export function abnormalReason(event, batch, reply, risk) {
  if (event?.state === 'FAILED' || event?.state === 'UNKNOWN' || event?.state === 'STALE') {
    return reasonText(event.reason) || `事件处理${stateLabel(event.state)}`
  }
  if (reply?.send_status === 'FAILED') {
    return sendFailureReason(reply)
  }
  if (reply?.send_status === 'UNKNOWN') return '发送结果未知，需要核实原始发送记录'
  if (reply?.delivery_state === 'UNKNOWN') return '交付结果未知'
  if (risk?.length && risk.some((r) => r.requires_manual)) return '风控要求人工处理'
  return ''
}

export function isException(event, batch, reply, risks) {
  if (['FAILED', 'UNKNOWN', 'STALE'].includes(event?.state)) return true
  if (['FAILED', 'UNKNOWN'].includes(reply?.send_status)) return true
  if (reply?.delivery_state === 'UNKNOWN') return true
  return risks.some((r) => r.requires_manual)
}
export function isPending(event, reply) {
  if (['OBSERVED', 'BUFFERING', 'PROCESSING'].includes(event?.state)) return true
  if (event?.manual_required) return true
  return ['PENDING_APPROVAL', 'QUEUED', 'CLAIMED', 'PENDING_SEND', 'SENDING', 'SENT_UNVERIFIED'].includes(reply?.send_status)
}
export function pendingText(event, reply) {
  if (reply?.send_status === 'PENDING_APPROVAL') return '待审核'
  if (['QUEUED', 'CLAIMED', 'PENDING_SEND', 'SENDING'].includes(reply?.send_status)) return '等待发送'
  if (reply?.send_status === 'SENT_UNVERIFIED') return '待确认交付'
  if (event?.manual_required) return '待人工'
  if (event?.state === 'PROCESSING') return '生成中'
  if (event?.state === 'BUFFERING') return '等待批次'
  if (event?.state === 'OBSERVED') return '待确认'
  return '待处理'
}

export function isAcknowledgedException(event, baselineAt) {
  if (!baselineAt) return false
  const at = event?.updated_at || event?.observedAt
  return !!at && String(at) <= String(baselineAt)
}

export function isAcknowledgedPending(event, reply, baselineAt) {
  if (!baselineAt || !isPending(event, reply)) return false
  const at = event?.updated_at || event?.observedAt
  return !!at && String(at) <= String(baselineAt)
}

export function eventCategory(event, reply, risks = [], exceptionBaseline = null, pendingBaseline = null) {
  const exception = isException(event, null, reply, risks)
  const pending = isPending(event, reply)
  if (exception && !isAcknowledgedException(event, exceptionBaseline)) return 'exception'
  if (pending && !isAcknowledgedPending(event, reply, pendingBaseline)) return 'pending'
  if ((exception && isAcknowledgedException(event, exceptionBaseline))
      || (pending && isAcknowledgedPending(event, reply, pendingBaseline))) return 'other'
  if (event?.state === 'GENERATED') return 'generated'
  return 'other'
}


export function conclusion(event, batch, reply, risks) {
  const abnormal = abnormalReason(event, batch, reply, risks)
  if (abnormal) {
    const stage = reply?.send_status === 'FAILED' || reply?.send_status === 'UNKNOWN'
      ? '交付执行' : event?.state === 'STALE' ? '批次处理' : '事件处理'
    const title = reply?.send_status === 'UNKNOWN' ? '发送结果待核实'
      : reply?.send_status === 'FAILED' ? '发送失败'
      : event?.state === 'STALE' ? '消息已过期' : event?.state === 'UNKNOWN' ? '处理结果未知' : '处理失败'
    return { tone: reply?.send_status === 'UNKNOWN' ? 'warn' : 'bad', title, detail: abnormal, stage,
      next: reply?.send_status === 'UNKNOWN' ? '打开开发者工具核对发送记录，不要直接重发。' : '查看交付执行记录，处理后再重新入队。' }
  }
  if (event?.state === 'SUPPRESSED') {
    return { tone: 'warn', title: '未进入生成', detail: reasonText(event.reason) || '消息被准入或风控规则拦截。',
      stage: '准入判断', next: '确认这是否是预期拦截；风控拦截不是系统异常。' }
  }
  if (event?.state === 'OBSERVED' || event?.state === 'BUFFERING') {
    return { tone: 'wait', title: '等待处理', detail: '消息已进入系统，但还没有完成批次处理。', stage: '消息处理',
      next: '等待防抖结束；如持续不动，检查工作流是否运行。' }
  }
  if (event?.state === 'PROCESSING') {
    return { tone: 'wait', title: '正在生成', detail: '当前批次正在调用智能回复。', stage: 'AI 回复生成',
      next: '等待生成完成。' }
  }
  if (reply?.delivery_state === 'CONFIRMED') {
    return { tone: 'ok', title: '已交付', detail: '浏览器端已确认消息出现。', stage: '交付确认',
      next: '无需处理。' }
  }
  if (reply?.send_status === 'SENT_UNVERIFIED') {
    return { tone: 'warn', title: '已发送，待确认交付', detail: '已看到发出的消息气泡，但 SR 交付状态还没有确认。', stage: '交付确认',
      next: '重试 SR 交付确认，不要重新发送。' }
  }
  if (reply?.send_status === 'PENDING_APPROVAL') {
    return { tone: 'warn', title: '等待发送审核', detail: '回复已生成，正在等待操作者确认。', stage: '发送审核',
      next: '在业务工作台审核通过后进入发送队列。' }
  }
  if (['QUEUED', 'CLAIMED', 'PENDING_SEND', 'SENDING'].includes(reply?.send_status)) {
    return { tone: 'wait', title: '等待发送', detail: '回复已生成，已经进入发送链路。', stage: '交付执行',
      next: '等待浏览器发送结果。' }
  }
  if (reply?.send_status === 'FAILED') {
    return { tone: 'bad', title: '发送失败', detail: sendFailureReason(reply), stage: '交付执行',
      next: '查看失败原因，处理后再进入发送队列。' }
  }
  if (event?.state === 'GENERATED') {
    return { tone: 'ok', title: '回复已生成，尚未发送', detail: '智能回复已生成，还没有进入真实聊天。', stage: 'AI 回复生成',
      next: '确认内容后加入发送队列。' }
  }
  return { tone: 'muted', title: stateLabel(event?.state), detail: reasonText(event?.reason) || '暂无诊断结论。', stage: '事件处理', next: '查看处理链路。' }
}

export function countOverview(events, replies, risks, exceptionBaseline = null, pendingBaseline = null) {
  const categories = events.map((event) => {
    const reply = replies.find((x) => x.batch_id === event.batch_id)
    return eventCategory(event, reply, risks.filter((r) => r.event_id === event.event_id),
      exceptionBaseline, pendingBaseline)
  })
  return {
    total: categories.length,
    abnormal: categories.filter((c) => c === 'exception').length,
    pending: categories.filter((c) => c === 'pending').length,
    generated: categories.filter((c) => c === 'generated').length,
    other: categories.filter((c) => c === 'other').length,
  }
}

export function buildChain(event, batch, reply, risks, logs) {
  if (!event) return []
  const related = (needle) => logs.filter((l) => needle && JSON.stringify(l).includes(needle))
  const nodes = [
    { title: '消息采集', duration: '', reason: '', tone: 'ok', logs: related(event.event_id) },
    { title: '会话与身份识别', duration: '', reason: event.externalUserId ? '' : '外层身份未确认',
      tone: event.externalUserId ? 'ok' : 'warn', logs: related(event.conversation_key) },
    { title: '消息去重', duration: '', reason: '',
      tone: event.dedupe?.stable ? 'ok' : 'muted', logs: related(event.event_id) },
  ]
  if (!batch) {
    nodes.push({ title: '批次处理', duration: '', reason: '尚未进入批次', tone: 'muted', logs: [] })
    return nodes
  }
  const batchBad = ['FAILED', 'UNKNOWN', 'STALE'].includes(batch.state)
  nodes.push({ title: '批次处理', duration: batch.latency_ms != null ? `${Math.round(batch.latency_ms)} ms` : '',
    reason: batchBad ? reasonText(batch.reason) || '批次处理异常' : '',
    tone: batchBad ? 'bad' : 'ok', logs: related(batch.batch_id) })
  if (!reply) {
    nodes.push({ title: 'AI 回复生成', duration: '', reason: batch.state === 'GENERATED' ? '等待回复记录' : '未生成回复', tone: 'muted', logs: [] })
    return nodes
  }
  const sendBad = ['FAILED', 'UNKNOWN'].includes(reply.send_status)
  const sendTone = sendBad ? 'bad' : reply.send_status === 'SENT_UNVERIFIED' ? 'warn' : ['QUEUED', 'CLAIMED', 'PENDING_SEND', 'SENDING'].includes(reply.send_status) ? 'wait' : 'ok'
  nodes.push({ title: 'AI 回复生成', duration: '', reason: reply.content ? '' : '回复没有正文',
    tone: reply.content ? 'ok' : 'muted', logs: related(reply.reply_id) })
  nodes.push({ title: '交付执行', duration: '', reason: sendBad ? sendFailureReason(reply) : '',
    tone: sendTone, logs: related(reply.reply_id) })
  nodes.push({ title: '交付确认', duration: '', reason: reply.delivery_state === 'UNKNOWN' ? '交付结果未知' : reply.send_status === 'SENT_UNVERIFIED' ? '等待交付确认' : reply.delivery_state !== 'CONFIRMED' ? '尚未确认' : '',
    tone: reply.delivery_state === 'CONFIRMED' ? 'ok' : reply.delivery_state === 'UNKNOWN' ? 'bad' : 'warn',
    logs: related(reply.reply_id) })
  return nodes
}
