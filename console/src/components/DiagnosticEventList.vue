<script setup>
import { computed, ref } from 'vue'
import { Search } from 'lucide-vue-next'
import { abnormalReason, eventCategory, isAcknowledgedException, isAcknowledgedPending, isException, isPending, pendingText, replyForEvent, stateLabel } from '../lib/diagnostics.js'

const props = defineProps({
  events: { type: Array, default: () => [] },
  batches: { type: Array, default: () => [] },
  replies: { type: Array, default: () => [] },
  risks: { type: Array, default: () => [] },
  names: { type: Object, default: () => ({}) },
  baselineAt: { type: String, default: null },
  pendingBaselineAt: { type: String, default: null },
  selectedId: { type: String, default: null },
})
const emit = defineEmits(['select'])
const query = ref('')
const filter = ref('all')

const categories = [
  { key: 'exception', label: '异常', hint: '需要处理' },
  { key: 'pending', label: '待处理', hint: '等待或处理中' },
  { key: 'generated', label: '已生成', hint: '已完成生成' },
  { key: 'other', label: '其他', hint: '已取消或其他状态' },
]
const filters = [
  { key: 'all', label: '全部' },
  { key: 'exception', label: '异常' },
  { key: 'pending', label: '待处理' },
  { key: 'generated', label: '已生成' },
]

const allRows = computed(() => props.events.map((event) => {
  const reply = replyForEvent(event, props.batches, props.replies)
  const risks = props.risks.filter((r) => r.event_id === event.event_id)
  const exception = isException(event, null, reply, risks)
  const pending = isPending(event, reply)
  return {
    event, reply, risk: risks[0] || null,
    category: eventCategory(event, reply, risks, props.baselineAt, props.pendingBaselineAt),
    reason: abnormalReason(event, null, reply, risks),
    acknowledged: (exception && isAcknowledgedException(event, props.baselineAt))
      || (pending && isAcknowledgedPending(event, reply, props.pendingBaselineAt)),
    state: stateLabel(event.state),
    pendingLabel: pendingText(event, reply),
    time: event.updated_at || event.observedAt,
  }
}))
const counts = computed(() => Object.fromEntries([
  ['all', allRows.value.length],
  ...categories.map(({ key }) => [key, allRows.value.filter((row) => row.category === key).length]),
]))
const visibleRows = computed(() => allRows.value.filter((row) => {
  const text = `${row.event.content || ''} ${row.event.source || ''} ${row.reason}`
  if (query.value.trim() && !text.toLowerCase().includes(query.value.trim().toLowerCase())) return false
  if (filter.value === 'all') return true
  return row.category === filter.value
}))
const sections = computed(() => categories
  .filter(({ key }) => filter.value === 'all' || filter.value === key)
  .map((category) => ({
    ...category,
    rows: visibleRows.value.filter((row) => row.category === category.key),
  }))
  .filter((section) => section.rows.length))
function ownerOf(event) {
  const key = event?.conversation_key || ''
  return props.names[key] || props.names[event?.externalUserId] || ''
}
function ownerLabel(event) {
  const name = ownerOf(event)
  if (name) return name
  const thread = /(?:fb-thread[-:])(\d+)/.exec(event?.externalUserId || event?.conversation_key || '')
  if (thread) return `Thread ${thread[1].slice(-6)}`
  return '未命名会话'
}
function ownerInitial(event) {
  return ownerLabel(event).trim().slice(0, 1).toUpperCase() || '?'
}
function timeOf(value) {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}
function choose(id) { emit('select', id) }
</script>

<template>
  <section class="diag-list-panel">
    <div class="diag-list-tools">
      <div class="diag-search"><Search :size="14" /><input v-model="query" placeholder="搜索消息内容" /></div>
      <div class="diag-filters">
        <button v-for="item in filters" :key="item.key" :class="{ active: filter === item.key }" @click="filter = item.key">
          {{ item.label }}<b>{{ counts[item.key] }}</b>
        </button>
      </div>
    </div>
    <div class="diag-event-list">
      <section v-for="section in sections" :key="section.key" class="diag-event-section">
        <header class="diag-event-section-head">
          <span>{{ section.label }}</span><b>{{ section.rows.length }}</b><small>{{ section.hint }}</small>
        </header>
        <button
          v-for="row in section.rows" :key="row.event.event_id" class="diag-event-row"
          :class="{ active: row.event.event_id === selectedId, exception: row.category === 'exception' }"
          @click="choose(row.event.event_id)"
        >
          <span class="event-owner-line">
            <span class="event-owner-avatar">{{ ownerInitial(row.event) }}</span>
            <strong class="event-owner" dir="auto">{{ ownerLabel(row.event) }}</strong>
            <time>{{ timeOf(row.time) }}</time>
          </span>
          <span class="event-line-1">
            <strong dir="auto">{{ row.event.content || '（无正文）' }}</strong>
          </span>
          <span class="event-line-2">
            <span v-if="row.category === 'exception'" class="event-reason" dir="auto">{{ row.reason || row.state }}</span>
            <em v-else :class="{ warn: row.category === 'pending' }">{{ row.category === 'pending' ? row.pendingLabel : (row.acknowledged ? '已归档' : row.state) }}</em>
          </span>
        </button>
      </section>
      <div v-if="!sections.length" class="diag-empty">没有符合条件的事件</div>
    </div>
  </section>
</template>
