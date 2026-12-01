<script setup>
import { computed, ref } from 'vue'
import { Search } from 'lucide-vue-next'
import { abnormalReason, isException, isPending, replyForEvent, stateLabel } from '../lib/diagnostics.js'

const props = defineProps({
  events: { type: Array, default: () => [] },
  batches: { type: Array, default: () => [] },
  replies: { type: Array, default: () => [] },
  risks: { type: Array, default: () => [] },
  selectedId: { type: String, default: null },
})
const emit = defineEmits(['select'])
const query = ref('')
const filter = ref('all')

const rows = computed(() => {
  const list = props.events.map((event) => {
    const reply = replyForEvent(event, props.batches, props.replies)
    const risks = props.risks.filter((r) => r.event_id === event.event_id)
    return {
      event, reply, risk: risks[0] || null,
      exception: isException(event, null, reply, risks),
      pending: isPending(event, reply),
      reason: abnormalReason(event, null, reply, risks),
      state: stateLabel(event.state),
      time: event.updated_at || event.observedAt,
    }
  }).filter((row) => {
    const text = `${row.event.content || ''} ${row.event.source || ''} ${row.reason}`
    if (query.value.trim() && !text.toLowerCase().includes(query.value.trim().toLowerCase())) return false
    if (filter.value === 'exception') return row.exception
    if (filter.value === 'pending') return row.pending
    return true
  })
  return list.sort((a, b) => {
    if (a.exception !== b.exception) return a.exception ? -1 : 1
    return String(b.time || '').localeCompare(String(a.time || ''))
  })
})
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
        <button :class="{ active: filter === 'all' }" @click="filter = 'all'">全部</button>
        <button :class="{ active: filter === 'exception' }" @click="filter = 'exception'">异常</button>
        <button :class="{ active: filter === 'pending' }" @click="filter = 'pending'">待处理</button>
      </div>
    </div>
    <div class="diag-event-list">
      <button
        v-for="row in rows" :key="row.event.event_id" class="diag-event-row"
        :class="{ active: row.event.event_id === selectedId, exception: row.exception }"
        @click="choose(row.event.event_id)"
      >
        <span class="event-line-1">
          <strong dir="auto">{{ row.event.content || '（无正文）' }}</strong>
          <time>{{ timeOf(row.time) }}</time>
        </span>
        <span class="event-line-2">
          <span v-if="row.exception" class="event-reason" dir="auto">{{ row.reason || row.state }}</span>
          <em v-else :class="{ warn: row.pending }">{{ row.state }}</em>
        </span>
      </button>
      <div v-if="!rows.length" class="diag-empty">没有符合条件的事件</div>
    </div>
  </section>
</template>
