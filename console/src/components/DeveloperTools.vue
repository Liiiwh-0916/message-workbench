<script setup>
import { computed, ref, watch } from 'vue'
import { Search } from 'lucide-vue-next'
import JsonViewer from './JsonViewer.vue'
import { logLabel, rawLogKind } from '../lib/diagnostics.js'

const props = defineProps({
  batches: { type: Array, default: () => [] },
  replies: { type: Array, default: () => [] },
  logs: { type: Array, default: () => [] },
  initialTab: { type: String, default: 'batches' },
})
const tab = ref(props.initialTab || 'batches')
const selectedId = ref(null)
const query = ref('')

const items = computed(() => {
  if (tab.value === 'batches') return props.batches.map((b) => ({
    id: b.batch_id, title: b.state, subtitle: b.batch_id, time: b.updated_at, raw: b,
  }))
  if (tab.value === 'replies') return props.replies.map((r) => ({
    id: r.reply_id, title: r.send_status || r.delivery_state, subtitle: r.content, time: r.created_at, raw: r,
  }))
  return [...props.logs].reverse().map((l, i) => ({
    id: `${l.at}-${i}`, title: logLabel(l.kind), subtitle: rawLogKind(l) + (l.reason ? ` · ${l.reason}` : ''), time: l.at, raw: l,
  }))
})
const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  return q ? items.value.filter((i) => JSON.stringify(i).toLowerCase().includes(q)) : items.value
})
const selected = computed(() => filtered.value.find((i) => i.id === selectedId.value) || filtered.value[0] || null)
watch([tab, filtered], () => {
  if (!filtered.value.some((i) => i.id === selectedId.value)) selectedId.value = filtered.value[0]?.id || null
})
watch(tab, () => { selectedId.value = filtered.value[0]?.id || null; query.value = '' })
watch(() => props.initialTab, (value) => { if (value) tab.value = value })
function timeOf(value) {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}
</script>

<template>
  <section class="developer-tools">
    <div class="developer-tabs">
      <button :class="{ active: tab === 'batches' }" @click="tab = 'batches'">批次</button>
      <button :class="{ active: tab === 'replies' }" @click="tab = 'replies'">交付</button>
      <button :class="{ active: tab === 'logs' }" @click="tab = 'logs'">原始日志</button>
    </div>
    <div class="developer-grid">
      <section class="diag-list-panel">
        <div class="diag-list-tools"><div class="diag-search"><Search :size="14" /><input v-model="query" placeholder="搜索技术记录" /></div></div>
        <div class="diag-event-list">
          <button v-for="item in filtered" :key="item.id" class="diag-event-row" :class="{ active: item.id === selected?.id }" @click="selectedId = item.id">
            <span class="diag-event-main"><strong>{{ item.title }}</strong><span class="developer-subtitle">{{ item.subtitle || '—' }}</span></span>
            <span class="diag-event-side"><time>{{ timeOf(item.time) }}</time></span>
          </button>
          <div v-if="!filtered.length" class="diag-empty">暂无记录</div>
        </div>
      </section>
      <section class="developer-json">
        <header>{{ selected?.title || '详情' }}</header>
        <JsonViewer :raw="selected?.raw || null" />
      </section>
    </div>
  </section>
</template>
