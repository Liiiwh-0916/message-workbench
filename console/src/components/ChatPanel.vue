<script setup>
import { onBeforeUpdate, onMounted, onUnmounted, onUpdated, reactive, ref } from 'vue'
import { Languages, MessageSquare, PanelRight, RefreshCw } from 'lucide-vue-next'
import ReplyComposer from './ReplyComposer.vue'

const props = defineProps({
  conversation: { type: Object, default: null },
  groups: { type: Array, default: () => [] },
  draft: { type: Object, default: null },
  draftStatus: { type: Object, default: null },
  nextAction: { type: Object, default: null },
  busy: { type: Boolean, default: false },
  generating: { type: Boolean, default: false },
  lastUpdated: { type: Date, default: null },
  detailsOpen: { type: Boolean, default: false },
})
defineEmits(['refresh', 'toggle-details', 'action', 'manual', 'release', 'reject'])
const scroller = ref(null)
const translations = reactive({})
const translationLoading = reactive({})
let lastKey = null
let beforeTop = 0
let beforeBottom = true
let stickToBottom = true
let resizeObserver = null

function onScroll() {
  if (!scroller.value) return
  stickToBottom = scroller.value.scrollHeight - scroller.value.scrollTop - scroller.value.clientHeight < 48
}

onBeforeUpdate(() => {
  if (!scroller.value) return
  beforeTop = scroller.value.scrollTop
  beforeBottom = scroller.value.scrollHeight - scroller.value.scrollTop - scroller.value.clientHeight < 48
})
onUpdated(() => {
  if (!scroller.value) return
  const key = props.conversation?.key || null
  if (key !== lastKey || beforeBottom) scroller.value.scrollTop = scroller.value.scrollHeight
  else scroller.value.scrollTop = beforeTop
  lastKey = key
})
onMounted(() => {
  lastKey = props.conversation?.key || null
  requestAnimationFrame(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight })
  if (scroller.value) {
    resizeObserver = new ResizeObserver(() => {
      if (stickToBottom && scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
    })
    resizeObserver.observe(scroller.value)
  }
})
onUnmounted(() => { if (resizeObserver) resizeObserver.disconnect() })

function translationKey(item) { return item.key || `${item.direction}-${item.at}-${item.content}` }
function translationState(item) { return translations[translationKey(item)] || null }
function translationVisible(item) { return !!translationState(item)?.visible }
function translationBusy(item) { return !!translationLoading[translationKey(item)] }

async function toggleTranslation(item) {
  const key = translationKey(item)
  const existing = translations[key]
  if (existing) {
    if (existing.error) delete translations[key]
    else { existing.visible = !existing.visible; return }
  }
  translationLoading[key] = true
  try {
    const target = item.translationTarget
    const path = target?.userId && target?.conversationId && target?.messageId
      ? '/api/v1/integration/translate'
      : '/api/v1/integration/translate-text'
    const body = path.endsWith('/translate') ? target : { text: item.translationText || item.content || '' }
    const response = await fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
    const payload = await response.json().catch(() => ({}))
    if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`)
    translations[key] = {
      text: payload.zhReference || payload.translatedText || '',
      cached: !!payload.cached,
      visible: true,
      error: '',
    }
  } catch (error) {
    translations[key] = { text: '', visible: true, error: error?.message || '翻译失败' }
  } finally {
    translationLoading[key] = false
  }
}

function timeOf(value) {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
}
</script>

<template>
  <section class="chat-panel">
    <header class="chat-head">
      <div class="chat-person">
        <span class="avatar large">{{ conversation?.name ? conversation.name.slice(0, 1) : '?' }}</span>
        <div>
          <h2 dir="auto">{{ conversation ? (conversation.name || '待确认聊天对象') : '选择会话' }}</h2>
          <p>{{ conversation ? (conversation.name ? '客户会话' : '身份待确认') : '从左侧选择一个会话' }}</p>
        </div>
      </div>
      <div class="chat-head-actions">
        <span class="sync-time">{{ lastUpdated ? timeOf(lastUpdated) : '—' }}</span>
        <button class="icon-button" title="刷新" @click="$emit('refresh')"><RefreshCw :size="17" /></button>
        <button class="icon-button" title="会话详情" :class="{ active: detailsOpen }" @click="$emit('toggle-details')"><PanelRight :size="18" /></button>
      </div>
    </header>

    <div ref="scroller" class="chat-scroll" @scroll="onScroll">
      <div v-if="!conversation" class="chat-empty">
        <MessageSquare :size="32" /><h3>选择一个会话</h3><p>左侧展示真实与人工辅助会话。</p>
      </div>
      <div v-else class="thread">
        <div v-for="(group, index) in groups" :key="group.key || index" class="message-group" :class="group.direction">
          <div v-if="group.direction === 'inbound'" class="group-avatar">{{ conversation.name ? conversation.name.slice(0, 1) : '?' }}</div>
          <div class="group-content">
            <div class="group-meta">
              <span>{{ group.direction === 'inbound' ? (conversation.name || '客户') : '我' }}</span>
              <time>{{ timeOf(group.at) }}</time>
              <span v-if="group.manual">人工录入</span>
              <span v-if="group.kind === 'reply'" class="ai-history">AI 已交付</span>
            </div>
            <div v-for="item in group.items" :key="item.key" class="bubble-item">
              <div class="bubble-line">
                <div class="bubble" :class="{ 'ai-bubble': item.kind === 'reply' }" dir="auto">
                  {{ item.content || '（无正文）' }}
                </div>
                <button
                  v-if="item.translationTarget || item.translationText"
                  class="translate-action"
                  :class="{ active: translationVisible(item) }"
                  :disabled="translationBusy(item)"
                  :title="translationVisible(item) ? '收起中文参考' : '翻译为中文'"
                  @click="toggleTranslation(item)"
                >
                  <Languages :size="14" />
                  <span>{{ translationBusy(item) ? '译…' : translationVisible(item) ? '收起' : '译' }}</span>
                </button>
              </div>
              <div v-if="translationVisible(item)" class="translation-box">
                <span>中文参考<span v-if="translationState(item)?.cached"> · 已缓存</span></span>
                <p v-if="translationState(item)?.text" dir="auto">{{ translationState(item).text }}</p>
                <p v-else class="translation-error">{{ translationState(item)?.error || '翻译失败' }}</p>
              </div>
            </div>
          </div>
        </div>
        <div v-if="!groups.length" class="chat-empty compact"><MessageSquare :size="26" /><h3>暂无消息</h3></div>
      </div>
    </div>

    <ReplyComposer
      :draft="draft" :status="draftStatus" :next-action="nextAction" :busy="busy"
      :generating="generating" @action="$emit('action', $event)" @manual="$emit('manual')" @release="$emit('release')" @reject="$emit('reject')"
    />
  </section>
</template>
