<script setup>
import { computed, onMounted, onUnmounted, reactive, ref } from 'vue'
import { AlertCircle, Check, Clock3, ListOrdered, Send, ShieldCheck, X } from 'lucide-vue-next'

const props = defineProps({ conversations: { type: Array, default: () => [] } })
const emit = defineEmits(['close'])
const data = reactive({ current: null, items: [], counts: {}, nextSendInSeconds: 0, jitter: {}, pausedReason: null, approvalRequired: false })
const error = ref('')
const loading = ref(true)
let timer = null

const statusMeta = {
  PENDING_APPROVAL: { label: '待审核', tone: 'warn', step: 2 },
  QUEUED: { label: '排队中', tone: 'wait', step: 3 },
  CLAIMED: { label: '发送中', tone: 'wait', step: 3 },
  SENDING: { label: '发送中', tone: 'wait', step: 3 },
  PENDING_SEND: { label: '发送中', tone: 'wait', step: 3 },
  SENT_UNVERIFIED: { label: '待确认交付', tone: 'warn', step: 4 },
  UNKNOWN: { label: '结果待核实', tone: 'bad', step: 3 },
  FAILED: { label: '发送失败', tone: 'bad', step: 3 },
}
const steps = ['生成', '审核', '发送', '确认']
const activeItems = computed(() => data.items.filter((item) => ['QUEUED', 'CLAIMED', 'SENDING', 'PENDING_SEND', 'PENDING_APPROVAL'].includes(item.send_status)))
const attentionItems = computed(() => data.items.filter((item) => ['SENT_UNVERIFIED', 'UNKNOWN', 'FAILED'].includes(item.send_status)))
const activeCount = computed(() => data.items.filter((item) => ['CLAIMED', 'SENDING', 'PENDING_SEND'].includes(item.send_status)).length)

function nameFor(item) {
  const conversation = props.conversations.find((c) => String(c.threadId || '') === String(item.target_thread_id || ''))
  if (conversation?.name) return conversation.name
  if (item.target_thread_id) return `Thread ${item.target_thread_id}`
  return '待确认会话'
}
function meta(item) { return statusMeta[item.send_status] || { label: item.send_status || '处理中', tone: 'muted', step: 1 } }
function stepState(item, index) {
  const current = meta(item).step
  if (index < current) return 'done'
  if (index === current) return 'active'
  return 'todo'
}
function age(item) {
  const seconds = Math.max(0, Math.round((Date.now() - new Date(item.created_at).getTime()) / 1000))
  if (seconds < 60) return `${seconds}s`
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h`
  return `${Math.floor(seconds / 86400)}d ${Math.floor((seconds % 86400) / 3600)}h`
}
function nextText() {
  if (data.pausedReason) return '队列已暂停'
  if (activeCount.value) return '当前发送中'
  if (data.nextSendInSeconds > 0) return `下一条约 ${Math.ceil(data.nextSendInSeconds)} 秒后`
  return '等待领取'
}
async function refresh() {
  try {
    const response = await fetch('/api/v1/send-queue/items')
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    Object.assign(data, await response.json())
    error.value = ''
  } catch (e) { error.value = e?.message || '队列读取失败' } finally { loading.value = false }
}
onMounted(() => { refresh(); timer = setInterval(refresh, 1000) })
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<template>
  <div class="queue-drawer-backdrop" @click.self="emit('close')">
    <aside class="queue-drawer">
      <header class="queue-drawer-head">
        <div><h2>发送队列</h2><p>串行发送 · 随机间隔 {{ data.jitter.minSeconds ?? 5 }}～{{ data.jitter.maxSeconds ?? 10 }} 秒</p></div>
        <button class="icon-button" title="关闭" @click="emit('close')"><X :size="17" /></button>
      </header>

      <div v-if="error" class="queue-error"><AlertCircle :size="15" /><span>{{ error }}</span></div>
      <div v-if="data.pausedReason" class="queue-paused"><AlertCircle :size="15" /><span>队列暂停：{{ data.pausedReason }}</span></div>

      <div class="queue-status-line">
        <span><b>{{ activeCount }}</b> 发送中</span>
        <span><b>{{ data.counts.queued || 0 }}</b> 排队</span>
        <span><b>{{ data.counts.pendingApproval || 0 }}</b> 待审核</span>
        <span><b>{{ (data.counts.sentUnverified || 0) + (data.counts.unknown || 0) }}</b> 待处理</span>
      </div>
      <p class="queue-next"><Clock3 :size="13" />{{ nextText() }}</p>

      <div v-if="loading" class="queue-empty">正在读取队列…</div>
      <div v-else-if="!activeItems.length && !attentionItems.length" class="queue-empty"><ListOrdered :size="22" /><span>当前没有等待发送的回复</span></div>

      <div v-else class="queue-list">
        <div v-if="data.current" class="queue-current">
          <div class="queue-item-head"><span class="queue-position">#{{ data.current.position }}</span><strong>{{ nameFor(data.current) }}</strong><em :class="meta(data.current).tone">{{ meta(data.current).label }}</em></div>
          <p class="queue-content">{{ data.current.content || '（无正文）' }}</p>
          <div class="queue-progress">
            <span v-for="(step, index) in steps" :key="step" :class="stepState(data.current, index + 1)">
              <Check v-if="stepState(data.current, index + 1) === 'done'" :size="11" /><i v-else></i>{{ step }}
            </span>
          </div>
        </div>

        <div v-if="activeItems.length" class="queue-section">
          <header>发送队列 <b>{{ activeItems.length }}</b></header>
          <div v-for="item in activeItems" :key="item.reply_id" class="queue-item">
            <div class="queue-item-head"><span class="queue-position">#{{ item.position }}</span><strong>{{ nameFor(item) }}</strong><em :class="meta(item).tone">{{ meta(item).label }}</em></div>
            <p class="queue-content">{{ item.content || '（无正文）' }}</p>
            <div class="queue-item-foot">
              <div class="queue-progress">
                <span v-for="(step, index) in steps" :key="step" :class="stepState(item, index + 1)">
                  <Check v-if="stepState(item, index + 1) === 'done'" :size="11" /><i v-else></i>{{ step }}
                </span>
              </div>
              <time>{{ age(item) }}</time>
            </div>
          </div>
        </div>

        <div v-if="attentionItems.length" class="queue-section queue-attention">
          <header>待确认 / 需处理 <b>{{ attentionItems.length }}</b></header>
          <div v-for="item in attentionItems.slice(0, 5)" :key="item.reply_id" class="queue-item">
            <div class="queue-item-head"><span class="queue-position">#{{ item.position }}</span><strong>{{ nameFor(item) }}</strong><em :class="meta(item).tone">{{ meta(item).label }}</em></div>
            <p class="queue-content">{{ item.content || '（无正文）' }}</p>
            <div class="queue-item-foot"><div class="queue-progress"><span v-for="(step, index) in steps" :key="step" :class="stepState(item, index + 1)"><Check v-if="stepState(item, index + 1) === 'done'" :size="11" /><i v-else></i>{{ step }}</span></div><time>{{ age(item) }}</time></div>
          </div>
          <p v-if="attentionItems.length > 5" class="queue-more">仅展示最近 5 条，共 {{ attentionItems.length }} 条待处理记录。</p>
        </div>
      </div>

      <footer class="queue-drawer-foot"><ShieldCheck :size="14" /><span>发送仍需通过目标会话、审核和浏览器校验</span></footer>
    </aside>
  </div>
</template>
