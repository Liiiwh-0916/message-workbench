<script setup>
import { computed, ref, watch } from 'vue'
import { AlertCircle, FlaskConical, ListPlus, MoreHorizontal, RefreshCw } from 'lucide-vue-next'
import DiagnosticEventList from './DiagnosticEventList.vue'
import DiagnosticEventDetail from './DiagnosticEventDetail.vue'
import DiagnosticChain from './DiagnosticChain.vue'
import DeveloperTools from './DeveloperTools.vue'
import JsonViewer from './JsonViewer.vue'
import { batchForEvent, buildChain, countOverview, isAcknowledgedException, isAcknowledgedPending, isException, isPending, replyForEvent, riskForEvent, riskReasonText, sourceLabel, stateLabel } from '../lib/diagnostics.js'

const props = defineProps({
  events: { type: Array, default: () => [] },
  batches: { type: Array, default: () => [] },
  replies: { type: Array, default: () => [] },
  risks: { type: Array, default: () => [] },
  names: { type: Object, default: () => ({}) },
  logs: { type: Array, default: () => [] },
  status: { type: Object, default: null },
})
const emit = defineEmits(['refresh', 'test', 'batch-test', 'clear-exceptions', 'clear-pending', 'clear-test'])
const mode = ref('events')
const developerTab = ref('batches')
const selectedEventId = ref(null)
const selectedRiskId = ref(null)
const overview = computed(() => countOverview(props.events, props.replies, props.risks, props.status?.diagnosticBaselineAt, props.status?.diagnosticPendingBaselineAt))

const orderedEvents = computed(() => [...props.events].sort((a, b) => {
  const ar = isException(a, batchForEvent(a, props.batches), replyForEvent(a, props.batches, props.replies), riskForEvent(a, props.risks))
  const br = isException(b, batchForEvent(b, props.batches), replyForEvent(b, props.batches, props.replies), riskForEvent(b, props.risks))
  if (ar !== br) return ar ? -1 : 1
  return String(b.updated_at || b.observedAt || '').localeCompare(String(a.updated_at || a.observedAt || ''))
}))
function archivedEvent(event) {
  const reply = replyForEvent(event, props.batches, props.replies)
  const risks = riskForEvent(event, props.risks)
  return (isException(event, batchForEvent(event, props.batches), reply, risks)
      && isAcknowledgedException(event, props.status?.diagnosticBaselineAt))
    || (isPending(event, reply)
      && isAcknowledgedPending(event, reply, props.status?.diagnosticPendingBaselineAt))
}
watch([orderedEvents, () => props.status?.diagnosticBaselineAt, () => props.status?.diagnosticPendingBaselineAt],
  ([list]) => {
    const current = list.find((e) => e.event_id === selectedEventId.value)
    if (current && !archivedEvent(current)) return
    const next = list.find((e) => !archivedEvent(e)) || list[0]
    selectedEventId.value = next?.event_id || null
  }, { immediate: true })

const event = computed(() => props.events.find((e) => e.event_id === selectedEventId.value) || null)
const batch = computed(() => batchForEvent(event.value, props.batches))
const reply = computed(() => replyForEvent(event.value, props.batches, props.replies))
const risks = computed(() => riskForEvent(event.value, props.risks))
const chain = computed(() => buildChain(event.value, batch.value, reply.value, risks.value, props.logs))
const selectedRisk = computed(() => props.risks.find((r) => (r.risk_id || r.event_id) === selectedRiskId.value) || props.risks[0] || null)
watch(() => props.risks, (list) => {
  if (!list.some((r) => (r.risk_id || r.event_id) === selectedRiskId.value)) {
    selectedRiskId.value = list[0] ? (list[0].risk_id || list[0].event_id) : null
  }
}, { immediate: true })
const riskEvent = computed(() => props.events.find((e) => e.event_id === selectedRisk.value?.event_id) || null)
const riskLogs = computed(() => {
  const id = selectedRisk.value?.event_id
  return props.logs.filter((l) => id && JSON.stringify(l).includes(id)).slice(-12)
})
function timeOf(value) {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}
</script>

<template>
  <section class="diagnostics-v2">
    <header class="diag-topline">
      <nav class="diag-modes">
        <button :class="{ active: mode === 'events' }" @click="mode = 'events'">事件诊断</button>
        <button :class="{ active: mode === 'risks' }" @click="mode = 'risks'">风控记录</button>
        <button :class="{ active: mode === 'developer' }" @click="mode = 'developer'">开发者工具</button>
      </nav>

      <div class="diag-overview">
        <div><b>{{ overview.total }}</b><span>事件总数</span></div>
        <div><b>{{ overview.generated }}</b><span>已生成</span></div>
        <div :class="{ alert: overview.abnormal }"><b>{{ overview.abnormal }}</b><span>异常事件</span></div>
        <div :class="{ warn: overview.pending }"><b>{{ overview.pending }}</b><span>待处理</span></div>
      </div>

      <div class="diag-toolbar-actions">
        <button class="icon-button" title="刷新" @click="$emit('refresh')"><RefreshCw :size="16" /></button>
        <details class="diag-more">
          <summary title="更多操作"><MoreHorizontal :size="18" /></summary>
          <div>
            <button @click="$emit('test')"><FlaskConical :size="14" />合成测试</button>
            <button @click="$emit('batch-test')"><ListPlus :size="14" />批量录入</button>
            <button @click="$emit('clear-exceptions')">清空当前异常</button>
            <button @click="$emit('clear-pending')">清空当前待处理</button>
            <button @click="$emit('clear-test')">清理测试记录</button>
            <button @click="mode = 'developer'">开发者工具</button>
          </div>
        </details>
      </div>
    </header>

    <div v-if="mode === 'events'" class="diag-event-layout">
      <DiagnosticEventList :events="orderedEvents" :batches="batches" :replies="replies" :risks="risks" :names="names" :baseline-at="status?.diagnosticBaselineAt" :pending-baseline-at="status?.diagnosticPendingBaselineAt" :selected-id="selectedEventId" @select="selectedEventId = $event" />
      <DiagnosticEventDetail :event="event" :batch="batch" :reply="reply" :risks="risks" :logs="logs" @open-batch="developerTab = 'batches'; mode = 'developer'" />
      <DiagnosticChain :nodes="chain" />
    </div>

    <div v-else-if="mode === 'risks'" class="diag-risk-layout">
      <section class="diag-list-panel">
        <div class="diag-panel-title">风控记录 <span>{{ risks.length }}</span></div>
        <div class="diag-event-list">
          <button v-for="risk in risks" :key="risk.risk_id || risk.event_id" class="diag-event-row" :class="{ active: (risk.risk_id || risk.event_id) === (selectedRisk?.risk_id || selectedRisk?.event_id), exception: !risk.allowed || risk.requires_manual }" @click="selectedRiskId = risk.risk_id || risk.event_id">
            <span class="diag-event-main"><strong>{{ risk.allowed ? '放行' : '拦截' }}</strong><span v-if="risk.reason" class="diag-event-reason">{{ riskReasonText(risk.reason) }}</span></span>
            <span class="diag-event-side"><time>{{ timeOf(risk.created_at) }}</time><em :class="{ bad: !risk.allowed, warn: risk.requires_manual }">{{ risk.requires_manual ? '待人工' : '自动' }}</em></span>
          </button>
          <div v-if="!risks.length" class="diag-empty">暂无风控记录</div>
        </div>
      </section>
      <section class="diag-detail-panel">
        <div v-if="selectedRisk" class="diag-detail-scroll">
          <div class="diag-verdict" :class="!selectedRisk.allowed ? 'bad' : selectedRisk.requires_manual ? 'warn' : 'ok'">
            <div class="verdict-heading"><span>风控结论</span><b>{{ selectedRisk.allowed ? '已放行' : '已拦截' }}</b></div>
            <p>{{ riskReasonText(selectedRisk.reason) || '没有记录原因' }}</p>
            <dl><div><dt>人工处理</dt><dd>{{ selectedRisk.requires_manual ? '需要' : '不需要' }}</dd></div><div><dt>关联消息</dt><dd>{{ riskEvent?.content || '—' }}</dd></div></dl>
          </div>
          <section class="diag-section"><h3>关联事件</h3><dl class="diag-key-grid"><div><dt>来源</dt><dd>{{ sourceLabel(riskEvent?.source) }}</dd></div><div><dt>状态</dt><dd>{{ stateLabel(riskEvent?.state) }}</dd></div><div><dt>身份识别</dt><dd>{{ riskEvent?.externalUserId ? '已绑定外层身份' : '未确认' }}</dd></div><div><dt>时间</dt><dd>{{ timeOf(riskEvent?.updated_at || riskEvent?.observedAt) }}</dd></div></dl></section>
          <details class="diag-section"><summary>原始风控记录</summary><JsonViewer :raw="selectedRisk" /></details>
        </div>
        <div v-else class="diag-empty">选择一条风控记录</div>
      </section>
      <aside class="diag-chain-panel"><header>关联日志 <span>{{ riskLogs.length }}</span></header><div class="diag-log-list"><div v-for="(log, i) in riskLogs" :key="i"><time>{{ timeOf(log.at) }}</time><b>{{ log.kind }}</b><span>{{ log.reason || log.mode || '' }}</span></div><div v-if="!riskLogs.length" class="diag-empty">暂无关联日志</div></div></aside>
    </div>

    <DeveloperTools v-else :batches="batches" :replies="replies" :logs="logs" :initial-tab="developerTab" />
  </section>
</template>
