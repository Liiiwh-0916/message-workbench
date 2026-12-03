<script setup>
import { computed, onMounted, onUnmounted, reactive, watch } from 'vue'
import { AlertCircle, Check, CheckCircle2, Clock3, ListOrdered, LoaderCircle, Play, RefreshCw, Send, Square, Wifi, WifiOff, X } from 'lucide-vue-next'
import AppShell from './components/AppShell.vue'
import Sidebar from './components/Sidebar.vue'
import ConversationList from './components/ConversationList.vue'
import ChatPanel from './components/ChatPanel.vue'
import ConversationDetail from './components/ConversationDetail.vue'
import DiagnosticsLayout from './components/DiagnosticsLayout.vue'
import SetupPanel from './components/SetupPanel.vue'
import BatchIngestModal from './components/BatchIngestModal.vue'
import SendQueueDrawer from './components/SendQueueDrawer.vue'
import ManualBatchModal from './components/ManualBatchModal.vue'
import { replyStatus } from './lib/status.js'

const state = reactive({
  status: null, browser: null, events: [], batches: [], replies: [], risks: [], logs: [],
  loading: true, error: '', lastUpdated: null, busy: false, autoRefresh: true,
  view: 'inbox', selectedConversationKey: null, search: '', filter: 'all',
  detailsOpen: false,
  testOpen: false, batchOpen: false, manualBatchOpen: false, queueOpen: false, releaseOpen: false, releaseVerified: false,
  releaseTarget: '', releaseError: '', names: {},
})
const manual = reactive({ open: false, name: '', account: 'p07-account', thread: '', external: '', content: '', key: '', error: '', reuseCurrent: true })
const synthetic = reactive({ content: '', key: '', mode: 'NORMAL' })

const knownNames = {
  'dom:2c057fd193100a309e27177d': 'مروان ويوسف واروي احمد',
  'dom:9c664cd066138ebf15cef218': 'Andre Lwh',
  'fb-thread-1139321938682572': 'Mohamed Omar',
}
let timer = null
let refreshPromise = null

const isBusinessEvent = (event) => {
  if (event?.source?.startsWith('synthetic')) return false
  return !/^(console_lab|sim-|dryrun-)/.test(event?.conversation_key || '')
}
const scopedEvents = computed(() => state.view === 'inbox' ? state.events.filter(isBusinessEvent) : state.events)

function timeOf(value) {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}
function normalize(value) { return String(value || '').replace(/\s+/g, ' ').trim() }
function nameOf(key) { return state.names[key] || '' }
function conversationName(c) { return c?.name || '待确认聊天对象' }
const stateText = {
  OBSERVED: '已观察', BUFFERING: '等待中', PROCESSING: '生成中', GENERATED: '已生成',
  SUPPRESSED: '已取消', STALE: '已过期', UNKNOWN: '未知', FAILED: '失败', HANDOFF: '人工接管',
}

const promotedSourceIds = computed(() => new Set(
  state.events.filter((e) => e.source === 'observed_confirmed' && e.sourceMessageId).map((e) => e.sourceMessageId),
))

function threadIdFor(key, events) {
  for (const event of events) {
    const match = /^fb-thread:(\d+)$/.exec(event.externalUserId || '')
    if (match) return match[1]
  }
  const match = /^fb-thread-(\d+)$/.exec(key || '')
  return match ? match[1] : null
}

const mergedConversations = computed(() => {
  const raw = new Map()
  for (const event of scopedEvents.value) {
    const key = event.conversation_key || 'unknown'
    if (!raw.has(key)) {
      raw.set(key, {
        key, name: nameOf(key), events: [], replies: [], latestReply: null,
        pendingObserved: null, latestAt: event.updated_at || event.observedAt,
        lastContent: event.content || '', unread: 0, externalUserId: '',
        threadId: null,
      })
    }
    const g = raw.get(key)
    g.events.push(event)
    if (event.externalUserId) g.externalUserId = event.externalUserId
    const when = event.updated_at || event.observedAt
    if (!g.latestAt || String(when).localeCompare(String(g.latestAt)) >= 0) {
      g.latestAt = when
      g.lastContent = event.content || g.lastContent
    }
  }
  for (const g of raw.values()) {
    const batchIds = new Set(g.events.map((e) => e.batch_id).filter(Boolean))
    g.replies = state.replies.filter((r) => batchIds.has(r.batch_id))
      .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
    g.latestReply = g.replies[0] || null
    g.threadId = threadIdFor(g.key, g.events)
  }

  const buckets = new Map()
  const aliases = new Map()
  const passthrough = []
  for (const g of raw.values()) {
    if (!g.threadId) { passthrough.push(g); aliases.set(g.key, g.key); continue }
    if (!buckets.has(g.threadId)) buckets.set(g.threadId, [])
    buckets.get(g.threadId).push(g)
  }

  const merged = []
  for (const bucket of buckets.values()) {
    const named = bucket.find((g) => g.name)
    const canonical = named || bucket.find((g) => !g.key.startsWith('dom:')) || bucket[0]
    for (const g of bucket) aliases.set(g.key, canonical.key)
    const events = [...new Map(bucket.flatMap((g) => g.events).map((e) => [e.event_id, e])).values()]
    const replies = [...new Map(bucket.flatMap((g) => g.replies).map((r) => [r.reply_id, r])).values()]
    replies.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
    events.sort((a, b) => String(a.updated_at || a.observedAt).localeCompare(String(b.updated_at || b.observedAt)))
    const latest = events[events.length - 1]
    const pending = events
      .filter((e) => e.source === 'bitbrowser_dom' && e.direction === 'inbound'
        && e.state === 'OBSERVED' && e.externalUserId)
      .filter((e) => !e.promotedFrom && (!e.sourceMessageId || !promotedSourceIds.value.has(e.sourceMessageId)))
      .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)))[0] || null
    const base = {
      ...canonical,
      key: canonical.key,
      name: bucket.find((g) => g.name)?.name || '',
      events,
      replies,
      latestReply: replies[0] || null,
      latestAt: latest ? (latest.updated_at || latest.observedAt) : canonical.latestAt,
      lastContent: latest?.content || canonical.lastContent,
      pendingObserved: pending,
      unread: events.filter((e) => ['BUFFERING', 'PROCESSING'].includes(e.state)).length + (pending ? 1 : 0),
      externalUserId: events.find((e) => (e.externalUserId || '').startsWith('fb-thread:'))?.externalUserId
        || canonical.externalUserId,
      threadId: canonical.threadId,
    }
    base.time = timeOf(base.latestAt)
    merged.push(base)
  }
  for (const g of passthrough) {
    g.time = timeOf(g.latestAt)
    merged.push(g)
  }
  return { groups: merged.sort((a, b) => String(b.latestAt).localeCompare(String(a.latestAt))), aliases }
})

const conversationGroups = computed(() => mergedConversations.value.groups)
const conversationAliases = computed(() => mergedConversations.value.aliases)

const filteredConversations = computed(() => conversationGroups.value.filter((c) => {
  const query = state.search.trim().toLowerCase()
  if (query && !`${conversationName(c)} ${c.lastContent}`.toLowerCase().includes(query)) return false
  if (state.filter === 'pending') {
    const rs = c.latestReply ? replyStatus(c.latestReply).key : null
    return !!c.pendingObserved || ['READY', 'PENDING_APPROVAL', 'QUEUED', 'CLAIMED', 'SENDING', 'SENT_UNVERIFIED', 'SEND_FAILED', 'DRY_RUN'].includes(rs)
  }
  if (state.filter === 'exception') {
    const rs = c.latestReply ? replyStatus(c.latestReply).key : null
    return ['SEND_UNKNOWN', 'DELIVERY_UNKNOWN'].includes(rs) || c.events.some((e) => ['FAILED', 'STALE'].includes(e.state))
  }
  return true
}))

const selectedConversation = computed(() => {
  if (!state.selectedConversationKey) return null
  const key = conversationAliases.value.get(state.selectedConversationKey) || state.selectedConversationKey
  return conversationGroups.value.find((c) => c.key === key) || null
})

function ensureVisibleSelection() {
  const visible = filteredConversations.value
  if (!visible.length) { state.selectedConversationKey = null; return }
  const resolved = conversationAliases.value.get(state.selectedConversationKey) || state.selectedConversationKey
  if (!resolved || !visible.some((c) => c.key === resolved)) {
    state.selectedConversationKey = visible[0].key
  } else if (resolved !== state.selectedConversationKey) {
    state.selectedConversationKey = resolved
  }
}
watch([() => state.filter, () => state.search], ensureVisibleSelection)

const rawDraft = computed(() => selectedConversation.value?.latestReply || null)
const selectedDraft = computed(() => rawDraft.value?.delivery_state === 'CONFIRMED' ? null : rawDraft.value)
const draftStatus = computed(() => selectedDraft.value ? replyStatus(selectedDraft.value) : null)
const generating = computed(() => !!selectedConversation.value && !rawDraft.value
  && selectedConversation.value.events.some((e) => ['BUFFERING', 'PROCESSING'].includes(e.state)))

const messageGroups = computed(() => {
  const c = selectedConversation.value
  if (!c) return []
  const items = c.events
    .filter((e) => e.source !== 'observed_confirmed')
    .map((e) => {
      const batchReply = c.replies.find((r) => r.batch_id === e.batch_id) || null
      const matchedOutbound = e.direction === 'outbound'
        ? c.replies.find((r) => r.assistant_message_id && normalize(r.content) === normalize(e.content)) || null
        : null
      let translationTarget = null
      if (e.direction === 'inbound' && batchReply?.sr_user_message_id) {
        translationTarget = {
          userId: batchReply.user_id, conversationId: batchReply.conversation_id,
          messageId: batchReply.sr_user_message_id,
        }
      } else if (e.direction === 'outbound' && matchedOutbound?.assistant_message_id) {
        translationTarget = {
          userId: matchedOutbound.user_id, conversationId: matchedOutbound.conversation_id,
          messageId: matchedOutbound.assistant_message_id,
        }
      }
      return {
        key: e.event_id, kind: 'event', content: e.content,
        direction: e.direction === 'outbound' ? 'outbound' : 'inbound',
        at: e.updated_at || e.observedAt, manual: e.source === 'manual_assisted',
        translationTarget, translationText: e.content,
      }
    })
  for (const reply of c.replies.filter((r) => r.delivery_state === 'CONFIRMED')) {
    const content = normalize(reply.content)
    if (!content) continue
    const at = reply.sent_at || reply.created_at
    const stamp = new Date(at).getTime()
    const duplicate = c.events.some((e) => e.direction === 'outbound'
      && normalize(e.content) === content && Math.abs(new Date(e.updated_at || e.observedAt).getTime() - stamp) < 15 * 60 * 1000)
    if (duplicate) continue
    items.push({
      key: reply.reply_id, kind: 'reply', content: reply.content, direction: 'outbound', at, reply,
      translationText: reply.content,
      translationTarget: reply.assistant_message_id ? {
        userId: reply.user_id, conversationId: reply.conversation_id,
        messageId: reply.assistant_message_id,
      } : null,
    })
  }
  items.sort((a, b) => String(a.at).localeCompare(String(b.at)))
  const groups = []
  for (const item of items) {
    const stamp = new Date(item.at).getTime()
    let group = groups[groups.length - 1]
    if (!group || group.direction !== item.direction || Math.abs(stamp - group.lastStamp) > 5 * 60 * 1000) {
      group = { key: `${item.direction}-${item.at}-${groups.length}`, direction: item.direction, at: item.at, lastStamp: stamp, items: [], manual: false, kind: null }
      groups.push(group)
    }
    group.items.push(item)
    group.lastStamp = stamp
    if (item.manual) group.manual = true
    if (item.kind === 'reply') group.kind = 'reply'
  }
  return groups
})

const caps = computed(() => state.status?.capabilities || {})
const canQueue = computed(() => caps.value.canQueue ?? !!state.status?.autoSendEnabled)
const canTick = computed(() => caps.value.canTick ?? !!state.status?.running)
const canPromote = computed(() => caps.value.canPromote ?? !!state.status?.running)

const nextAction = computed(() => {
  const c = selectedConversation.value
  if (!c) return null
  if (c.pendingObserved) {
    return { kind: 'promote', label: canPromote.value ? '确认并提交' : '工作流已停止',
      detail: canPromote.value ? '确认这条观察消息归属当前会话。' : '启动工作流后才能提交。', icon: Check, disabled: !canPromote.value }
  }
  const r = rawDraft.value
  if (!r) {
    if (generating.value) return { kind: 'wait', label: '正在生成', detail: '等待智能回复返回。', icon: LoaderCircle, disabled: true }
    return null
  }
  const rs = replyStatus(r)
  if (rs.key === 'DELIVERED') return null
  if (rs.key === 'SEND_UNKNOWN' || rs.key === 'DELIVERY_UNKNOWN') {
    return { kind: 'verify', label: '核实发送记录', detail: '结果未知时不重发；打开诊断中心核实。', icon: AlertCircle }
  }
  if (rs.key === 'SENT_UNVERIFIED') return { kind: 'confirm', label: '重试 SR 确认', detail: '只确认交付，不重新发送。', icon: CheckCircle2 }
  if (rs.key === 'SENDING') return { kind: 'wait', label: '发送中', detail: '等待浏览器发送结果。', icon: LoaderCircle, disabled: true }
  if (rs.key === 'PENDING_APPROVAL') {
    return { kind: 'approve', label: '审核通过并发送', detail: '草稿已提交审核；通过后进入串行发送队列。', icon: CheckCircle2 }
  }
  if (rs.key === 'QUEUED') return { kind: 'wait', label: '已加入队列', detail: '队列按会话串行发送。', icon: Clock3, disabled: true }
  if (['READY', 'SEND_FAILED', 'DRY_RUN'].includes(rs.key)) {
    const needsApproval = !!state.status?.sendApprovalRequired
    return { kind: 'queue', label: canQueue.value ? (needsApproval ? '提交发送审核' : '加入发送队列') : '自动发送未启用',
      detail: canQueue.value ? (needsApproval ? '审核通过后才会进入串行发送队列。' : '由单一队列串行发送。') : '需要开启自动发送配置。', icon: Send, disabled: !canQueue.value }
  }
  return null
})

const detailRows = computed(() => {
  const c = selectedConversation.value
  if (!c) return []
  const r = rawDraft.value
  return [
    ['身份', c.name ? '已知客户' : '待确认'],
    ['处理', c.events.some((e) => e.state === 'PROCESSING') ? '生成中' : '已观察'],
    ['发送', r ? replyStatus(r).label : '无草稿'],
    ['交付', r?.delivery_state === 'CONFIRMED' ? '已交付' : r ? '未交付' : '—'],
    ['待处理', `${c.unread} 条`],
    ['最近消息', timeOf(c.latestAt)],
  ]
})

const queuePaused = computed(() => state.status?.queuePausedReason || '')
const queueAttentionCount = computed(() => state.replies.filter((r) => ['SENT_UNVERIFIED', 'UNKNOWN', 'FAILED'].includes(r.send_status)).length)
const queueCount = computed(() => state.status?.queuedCount || 0)

async function getJson(path) {
  const response = await fetch(path, { headers: { Accept: 'application/json' } })
  const type = response.headers.get('content-type') || ''
  if (!response.ok) throw new Error(`服务返回 HTTP ${response.status}`)
  if (!type.includes('json')) throw new Error('服务返回非 JSON 数据')
  return response.json()
}

async function executeRefresh() {
  try {
    const [status, browser, events, batches, replies, risks, logs] = await Promise.all([
      getJson('/api/v1/status'), getJson('/api/v1/browser/status'), getJson('/api/v1/events?limit=200'),
      getJson('/api/v1/batches?limit=100'), getJson('/api/v1/replies?limit=100'),
      getJson('/api/v1/risk-records?limit=100'), getJson('/api/v1/logs?limit=150'),
    ])
    state.status = status
    state.browser = browser
    state.events = events.events || []
    state.batches = batches.batches || []
    state.replies = replies.replies || []
    state.risks = risks.riskRecords || []
    state.logs = logs.logs || []
    state.lastUpdated = new Date()
    state.loading = false
    state.error = ''
    ensureVisibleSelection()
  } catch (error) {
    state.loading = false
    state.error = `刷新失败，保留上次数据：${error?.message || '服务不可达'}`
  }
}
function refresh() {
  if (refreshPromise) return refreshPromise
  const pending = executeRefresh().finally(() => { if (refreshPromise === pending) refreshPromise = null })
  refreshPromise = pending
  return pending
}
async function refreshAfterAction() {
  const pending = refreshPromise
  if (pending) { try { await pending } catch { /* stored in state */ } }
  return refresh()
}
function selectConversation(key) { state.selectedConversationKey = key }

async function action(path, body) {
  state.busy = true
  try {
    const response = await fetch(`/api/v1${path}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined,
    })
    if (!response.ok) {
      let detail = ''
      try { detail = (await response.json()).detail || '' } catch { /* ignore */ }
      throw new Error(detail || `HTTP ${response.status}`)
    }
    await refreshAfterAction()
    return true
  } catch (error) {
    state.error = error?.message || '操作失败'
    return false
  } finally { state.busy = false }
}

function startExperiment() { return action('/experiment/start', {}) }
function stopExperiment() { return action('/experiment/stop', { reason: 'console_stop' }) }
function confirmStopExperiment() {
  state.stopConfirmOpen = false
  return stopExperiment()
}
function connectBrowser() { return action('/browser/connect', {}) }
function disconnectBrowser() { return action('/browser/disconnect', { reason: 'console_disconnect' }) }
function tickNow() {
  if (!canTick.value) { state.error = '工作流已停止，无法处理到期批次'; return }
  return action('/engine/tick', {})
}
async function promoteObserved() {
  if (!canPromote.value) { state.error = '工作流已停止，无法提交观察消息'; return }
  const e = selectedConversation.value?.pendingObserved
  if (e) await action(`/observed/${encodeURIComponent(e.event_id)}/submit`, { confirmedBy: 'console_operator' })
}
async function queueReply() {
  if (!canQueue.value) { state.error = '自动发送未启用，不能加入发送队列'; return }
  if (selectedDraft.value?.reply_id) await action(`/replies/${encodeURIComponent(selectedDraft.value.reply_id)}/queue`, {})
}
async function retryConfirm() {
  const r = selectedDraft.value
  if (!r?.reply_id) return
  await action('/manual/delivery', {
    batchId: r.batch_id, assistantMessageId: r.assistant_message_id, userId: r.user_id,
    conversationId: r.conversation_id, generationAttempt: 1, confirmedBy: 'console_operator',
  })
}
async function resumeQueue() { await action('/send-queue/resume', {}) }
async function approveReply() {
  const r = selectedDraft.value
  if (r?.reply_id) await action(`/replies/${encodeURIComponent(r.reply_id)}/approve`, { confirmedBy: 'console_operator' })
}
async function rejectReply() {
  const r = selectedDraft.value
  if (r?.reply_id) await action(`/replies/${encodeURIComponent(r.reply_id)}/reject`, { reason: 'operator_rejected' })
}
async function toggleSendApproval(required) {
  await action('/settings/send-approval', { required: !!required })
}

function openReleaseUnknown() {
  if (nextAction.value?.kind !== 'verify') return
  state.releaseOpen = true
  state.releaseVerified = false
  state.releaseError = ''
  state.releaseTarget = selectedDraft.value?.target_thread_id || ''
}
async function submitReleaseUnknown() {
  const r = selectedDraft.value
  if (!r?.reply_id || !state.releaseVerified) return
  state.releaseError = ''
  state.busy = true
  try {
    const response = await fetch(`/api/v1/replies/${encodeURIComponent(r.reply_id)}/mark-not-sent`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        confirmedBy: 'console_operator',
        verifiedNotSent: true,
        targetThreadId: state.releaseTarget.trim() || null,
      }),
    })
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`)
    state.releaseOpen = false
    await refreshAfterAction()
  } catch (error) {
    state.releaseError = error?.message || '解除失败'
  } finally { state.busy = false }
}

async function loadSetup() {
  state.setupLoading = true
  state.setupError = ''
  try {
    const [options, profile] = await Promise.all([
      getJson('/api/v1/integration/options'),
      getJson('/api/v1/integration/profile'),
    ])
    state.setupOptions = options || { personas: [], businesses: [], channels: [] }
    state.setupProfile = profile || null
    const reply = selectedDraft.value || rawDraft.value
    state.setupConversationConfig = null
    if (reply?.user_id && reply?.conversation_id) {
      try {
        state.setupConversationConfig = await getJson(
          `/api/v1/integration/conversation-config?userId=${encodeURIComponent(reply.user_id)}&conversationId=${encodeURIComponent(reply.conversation_id)}`,
        )
      } catch { /* effective config is optional */ }
    }
  } catch (error) {
    state.setupError = error?.message || '无法读取 SR 装配信息'
  } finally { state.setupLoading = false }
}

async function saveSetup(payload) {
  state.setupSaving = true
  state.setupError = ''
  try {
    const response = await fetch('/api/v1/integration/profile', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
    })
    const body = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`)
    state.setupProfile = body
    await loadSetup()
  } catch (error) {
    state.setupError = error?.message || '装配保存失败'
  } finally { state.setupSaving = false }
}

async function applySetup() {
  const reply = selectedDraft.value || rawDraft.value
  if (!reply?.user_id || !reply?.conversation_id) {
    state.setupError = '当前会话没有可定位的 SR conversation；请先在业务工作台选择已生成回复的会话'
    return
  }
  state.setupSaving = true
  state.setupError = ''
  try {
    const response = await fetch('/api/v1/integration/profile/apply-conversation', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ userId: reply.user_id, conversationId: reply.conversation_id }),
    })
    const body = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(body.detail || `HTTP ${response.status}`)
    state.setupProfile = body
    await loadSetup()
  } catch (error) {
    state.setupError = error?.message || '应用到当前会话失败'
  } finally { state.setupSaving = false }
}

function setView(view) {
  state.view = view
  if (view === 'setup') loadSetup()
}

function handleNext(next) {
  const kind = next?.kind || nextAction.value?.kind
  if (kind === 'promote') promoteObserved()
  else if (kind === 'queue') queueReply()
  else if (kind === 'approve') approveReply()
  else if (kind === 'confirm') retryConfirm()
  else if (kind === 'verify') state.view = 'diagnostics'
}

function openManual() {
  const current = selectedConversation.value
  manual.open = true
  manual.error = ''
  manual.content = ''
  manual.key = ''
  manual.reuseCurrent = Boolean(current)
  manual.thread = state.selectedConversationKey || ''
  manual.name = current ? conversationName(current) : ''
  manual.external = current?.externalUserId || ''
  manual.account = state.status?.config?.account_key || 'p07-account'
}
function closeManual() { manual.open = false }
function saveName(key, name) {
  if (!key || !name.trim()) return
  state.names[key] = name.trim()
  try { localStorage.setItem('p05.conversationNames', JSON.stringify(state.names)) } catch { /* ignore */ }
}
async function submitManual() {
  if (!manual.content.trim()) return
  manual.error = ''
  state.busy = true
  try {
    const response = await fetch('/api/v1/manual/messages', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        content: manual.content,
        manualKey: manual.key.trim() || `manual-${Date.now()}`,
        accountKey: manual.account.trim() || 'p07-account',
        threadKey: manual.thread.trim() || `manual-thread-${Date.now()}`,
        externalUserId: manual.external.trim() || `manual-user-${Date.now()}`,
        displayName: manual.name.trim() || null,
      }),
    })
    if (!response.ok) { const payload = await response.json().catch(() => ({})); throw new Error(payload.detail || `HTTP ${response.status}`) }
    if (manual.reuseCurrent) saveName(manual.thread.trim(), manual.name)
    state.selectedConversationKey = manual.thread.trim()
    manual.open = false
    await refreshAfterAction()
  } catch (error) { manual.error = error?.message || '录入失败' } finally { state.busy = false }
}
async function clearDiagnosticExceptions() {
  if (!window.confirm('把当前所有异常标记为已归档？历史记录会保留，之后新产生的异常继续记录。')) return
  state.busy = true
  try {
    const response = await fetch('/api/v1/diagnostics/clear-exceptions', { method: 'POST' })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    await refreshAfterAction()
  } catch (error) { state.error = error?.message || '清理异常失败' } finally { state.busy = false }
}
async function clearDiagnosticPending() {
  if (!window.confirm('把当前所有待处理事件标记为已归档？历史记录会保留，之后新产生的待处理继续记录。')) return
  state.busy = true
  try {
    const response = await fetch('/api/v1/diagnostics/clear-pending', { method: 'POST' })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    await refreshAfterAction()
  } catch (error) { state.error = error?.message || '清理待处理失败' } finally { state.busy = false }
}
async function clearTestRecords() {
  if (!window.confirm('清理 synthetic、console_lab、sim-/dryrun- 和 TEST- 开头的测试记录？真实会话记录会保留。')) return
  state.busy = true
  try {
    if (state.status?.running) throw new Error('请先停止工作流再清理测试记录')
    const response = await fetch('/api/v1/diagnostics/clear-test-records', { method: 'POST' })
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`)
    await refreshAfterAction()
  } catch (error) { state.error = error?.message || '清理测试记录失败' } finally { state.busy = false }
}
async function submitSynthetic() {
  if (!synthetic.content.trim()) return
  state.busy = true
  try {
    await fetch('/api/v1/provider/mock-mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ mode: synthetic.mode }) })
    const response = await fetch('/api/v1/synthetic/messages', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ content: synthetic.content, testKey: synthetic.key.trim() || `diag-${Date.now()}`, conversationKey: 'console_lab', userKey: 'console_operator' }),
    })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    synthetic.content = ''
    synthetic.key = ''
    state.testOpen = false
    await refreshAfterAction()
  } catch (error) { state.error = error?.message || '测试写入失败' } finally { state.busy = false }
}
function onKeydown(event) { if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && manual.open) submitManual() }

/* Diagnostics */

onMounted(() => {
  state.names = { ...knownNames }
  try {
    const raw = localStorage.getItem('p05.conversationNames')
    if (raw) state.names = { ...state.names, ...JSON.parse(raw) }
  } catch { /* ignore */ }
  refresh()
  timer = setInterval(refresh, 1000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <AppShell>
    <template #sidebar><Sidebar :view="state.view" :running="!!state.status?.running" @navigate="setView" /></template>
    <template #topbar>
      <div class="topbar-title"><h1>{{ state.view === 'inbox' ? '消息工作台' : state.view === 'setup' ? '系统装配' : '诊断中心' }}</h1><span>{{ state.status?.running ? '运行中' : '已停止' }}</span></div>
      <div class="topbar-actions">
        <button class="queue-pill" title="查看发送队列" @click="state.queueOpen = true"><ListOrdered :size="15" />队列 <b>{{ (state.status?.queuedCount || 0) + (state.status?.pendingApprovalCount || 0) }}</b><span v-if="queueAttentionCount">· {{ queueAttentionCount }} 待处理</span><span v-else-if="state.status?.nextSendInSeconds > 0">· {{ Math.ceil(state.status.nextSendInSeconds) }}s</span></button>
        <label class="approval-toggle" title="打开后新提交的回复需要人工审核才会发送">
          <input type="checkbox" :checked="!!state.status?.sendApprovalRequired" :disabled="state.busy" @change="toggleSendApproval($event.target.checked)" />
          <span>发送审核</span>
        </label>
        <button class="status-button" :class="{ online: state.browser?.connected }" @click="state.browser?.connected ? null : connectBrowser()">
          <Wifi v-if="state.browser?.connected" :size="15" /><WifiOff v-else :size="15" />
          {{ state.browser?.connected ? '浏览器已连接' : '连接浏览器' }}
        </button>
        <span class="provider-label">{{ state.status?.providerMode || '—' }}</span>
        <button class="icon-button" title="刷新" @click="refresh"><RefreshCw :size="17" /></button>
        <button class="text-button" :disabled="state.busy || !canTick" @click="tickNow">立即处理</button>
        <button v-if="state.status?.capabilities?.canStart ?? !state.status?.running" class="primary-button" :disabled="state.busy" @click="startExperiment"><Play :size="15" />启动</button>
        <button v-else class="stop-button" :disabled="state.busy" @click="state.stopConfirmOpen = true"><Square :size="14" />停止</button>
      </div>
    </template>

    <div v-if="state.error" class="alert error"><AlertCircle :size="16" /><span>{{ state.error }}</span><button @click="refresh">重试</button></div>
    <div v-if="queuePaused" class="alert warn"><AlertCircle :size="16" /><span>发送队列已暂停：{{ queuePaused }} · 待发送 {{ queueCount }} 条</span><button :disabled="state.busy" @click="resumeQueue">恢复队列</button></div>

    <div v-if="state.view === 'inbox'" class="workbench" :class="{ 'details-open': state.detailsOpen }">
      <ConversationList
        :conversations="filteredConversations" :selected-key="selectedConversation?.key" :search="state.search" :filter="state.filter"
        @select="selectConversation" @manual="openManual" @batch-manual="state.manualBatchOpen = true" @update:search="state.search = $event" @update:filter="state.filter = $event"
      />
      <ChatPanel
        :conversation="selectedConversation" :groups="messageGroups" :draft="selectedDraft" :draft-status="draftStatus"
        :next-action="nextAction" :busy="state.busy" :generating="generating" :last-updated="state.lastUpdated"
        :details-open="state.detailsOpen" @refresh="refresh" @toggle-details="state.detailsOpen = !state.detailsOpen"
        @action="handleNext" @manual="openManual" @release="openReleaseUnknown" @reject="rejectReply"
      />
      <ConversationDetail
        v-if="state.detailsOpen" :conversation="selectedConversation" :rows="detailRows" :draft="selectedDraft"
        :draft-status="draftStatus" @close="state.detailsOpen = false"
      />
    </div>

    <SetupPanel
      v-else-if="state.view === 'setup'" :options="state.setupOptions" :profile="state.setupProfile"
      :account-key="state.status?.config?.account_key || 'p07-account'"
      :current-thread-key="selectedConversation?.key || ''"
      :current-user-id="(selectedDraft || rawDraft)?.user_id || ''"
      :current-conversation-id="(selectedDraft || rawDraft)?.conversation_id || ''"
      :effective="state.setupConversationConfig" :loading="state.setupLoading"
      :error="state.setupError" :busy="state.setupSaving" @refresh="loadSetup"
      @save="saveSetup" @apply="applySetup"
    />

    <DiagnosticsLayout
      v-else :events="state.events" :batches="state.batches" :replies="state.replies"
      :risks="state.risks" :names="state.names" :logs="state.logs" :status="state.status"
      @refresh="refresh" @test="state.testOpen = true" @batch-test="state.batchOpen = true" @clear-exceptions="clearDiagnosticExceptions" @clear-pending="clearDiagnosticPending" @clear-test="clearTestRecords"
    />

    <div v-if="manual.open" class="modal-backdrop" @click.self="closeManual">
      <section class="modal">
        <header><div><h2>录入真实消息</h2><p>人工录入，不自动读取；请确认参与者已同意。</p></div><button class="icon-button" @click="closeManual"><X :size="17" /></button></header>
        <div class="form-grid">
          <label>聊天对象姓名<input v-model="manual.name" placeholder="可选，仅本机显示" /></label>
          <label>Account Key<input v-model="manual.account" /></label>
          <label v-if="manual.reuseCurrent && selectedConversation">当前会话<input :value="conversationName(selectedConversation)" disabled /></label>
          <label v-else>Thread Key<input v-model="manual.thread" placeholder="同一聊天对象固定" /></label>
          <label>External User ID<input v-model="manual.external" placeholder="SR 身份绑定用" /></label>
        </div>
        <label class="full">消息正文<textarea v-model="manual.content" rows="4" @keydown="onKeydown" placeholder="粘贴真实消息…"></textarea></label>
        <label class="full">幂等键<input v-model="manual.key" placeholder="可留空" /></label>
        <p v-if="manual.error" class="form-error">{{ manual.error }}</p>
        <footer><button class="secondary-button" @click="closeManual">取消</button><button class="primary-button" :disabled="state.busy || !manual.content.trim()" @click="submitManual">提交到智能回复</button></footer>
      </section>
    </div>

    <div v-if="state.releaseOpen" class="modal-backdrop" @click.self="state.releaseOpen = false">
      <section class="modal narrow">
        <header><div><h2>确认这条消息没有发出</h2><p>只解除“发送前异常”造成的未知状态，不会标记为已发送。</p></div><button class="icon-button" @click="state.releaseOpen = false"><X :size="17" /></button></header>
        <div class="release-warning">
          <AlertCircle :size="17" />
          <p>请先在目标聊天中确认没有这条回复。解除后状态变为“发送失败”，由操作者重新加入队列；不会自动重发，也不会伪造 CONFIRMED。</p>
        </div>
        <label v-if="!selectedDraft?.target_thread_id" class="release-target">目标 Thread ID<input v-model="state.releaseTarget" placeholder="例如 1139321938682572" /></label>
        <label class="checkbox-row"><input v-model="state.releaseVerified" type="checkbox" />我已在目标聊天中确认没有这条消息</label>
        <p v-if="state.releaseError" class="form-error">{{ state.releaseError }}</p>
        <footer><button class="secondary-button" @click="state.releaseOpen = false">取消</button><button class="primary-button" :disabled="state.busy || !state.releaseVerified" @click="submitReleaseUnknown">解除未知状态</button></footer>
      </section>
    </div>

    <div v-if="state.stopConfirmOpen" class="modal-backdrop" @click.self="state.stopConfirmOpen = false">
      <section class="modal narrow">
        <header><div><h2>停止工作流？</h2><p>停止后调度器与浏览器观察都会停止；队列中的消息会保留。</p></div><button class="icon-button" @click="state.stopConfirmOpen = false"><X :size="17" /></button></header>
        <div class="release-warning"><AlertCircle :size="17" /><p>这是高风险操作。停止期间不会处理新消息，也不会发送队列中的消息。</p></div>
        <footer><button class="secondary-button" @click="state.stopConfirmOpen = false">取消</button><button class="stop-button" :disabled="state.busy" @click="confirmStopExperiment"><Square :size="14" />确认停止</button></footer>
      </section>
    </div>

    <SendQueueDrawer v-if="state.queueOpen" :conversations="conversationGroups" @close="state.queueOpen = false" />

    <ManualBatchModal
      v-if="state.manualBatchOpen" :conversations="conversationGroups"
      :account-key="state.status?.config?.account_key || 'p07-account'"
      :engine-running="!!state.status?.running" :send-approval-required="!!state.status?.sendApprovalRequired"
      @close="state.manualBatchOpen = false" @done="refreshAfterAction"
      @approval-changed="refreshAfterAction"
    />

    <BatchIngestModal v-if="state.batchOpen" :engine-running="!!state.status?.running" @close="state.batchOpen = false" @done="refreshAfterAction" />

    <div v-if="state.testOpen" class="modal-backdrop" @click.self="state.testOpen = false">
      <section class="modal narrow">
        <header><div><h2>合成测试消息</h2><p>写入测试会话，不进入真实业务会话。</p></div><button class="icon-button" @click="state.testOpen = false"><X :size="17" /></button></header>
        <div class="test-tools-form">
          <label>消息正文<textarea v-model="synthetic.content" rows="3" placeholder="测试内容"></textarea></label>
          <label>幂等键<input v-model="synthetic.key" placeholder="可留空" /></label>
          <label>模式<select v-model="synthetic.mode"><option value="NORMAL">正常</option><option value="SILENT">静默</option><option value="UNKNOWN">未知</option><option value="ERROR">异常</option></select></label>
        </div>
        <footer><button class="secondary-button" @click="state.testOpen = false">取消</button><button class="primary-button" :disabled="state.busy || !synthetic.content.trim()" @click="submitSynthetic">写入</button></footer>
      </section>
    </div>
  </AppShell>
</template>
