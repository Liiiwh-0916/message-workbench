<script setup>
import { computed, reactive, ref } from 'vue'
import { AlertCircle, CheckCircle2, UserRound, X } from 'lucide-vue-next'

const props = defineProps({
  conversations: { type: Array, default: () => [] },
  accountKey: { type: String, default: 'p07-account' },
  engineRunning: { type: Boolean, default: false },
  sendApprovalRequired: { type: Boolean, default: false },
})
const emit = defineEmits(['close', 'done', 'approval-changed'])

const selected = ref(new Set())
const form = reactive({
  content: '这是一条并发测试消息，用于验证同时到达时的业务处理。',
  protect: true,
  confirmed: false,
})
const run = reactive({ busy: false, done: false, results: [], error: '', approvalEnabled: false })

const candidates = computed(() => props.conversations.map((conversation) => ({
  ...conversation,
  externalUserId: conversation.externalUserId || (conversation.threadId ? `fb-thread:${conversation.threadId}` : ''),
})).filter((conversation) => conversation.name || conversation.externalUserId))
const usable = computed(() => candidates.value.filter((conversation) => conversation.externalUserId))
const selectedTargets = computed(() => usable.value.filter((conversation) => selected.value.has(conversation.key)))
const allSelected = computed(() => usable.value.length > 0 && selectedTargets.value.length === usable.value.length)
const selectedCount = computed(() => selectedTargets.value.length)

function toggle(key) {
  const next = new Set(selected.value)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  selected.value = next
}
function toggleAll() {
  selected.value = allSelected.value ? new Set() : new Set(usable.value.map((conversation) => conversation.key))
}
function close() { if (!run.busy) emit('close') }

async function enableApproval() {
  const response = await fetch('/api/v1/settings/send-approval', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ required: true }),
  })
  if (!response.ok) throw new Error('开启发送审核失败')
  run.approvalEnabled = true
  emit('approval-changed', true)
}

async function send() {
  if (!form.content.trim()) { run.error = '请输入消息内容'; return }
  if (!selectedTargets.value.length) { run.error = '请选择至少一个会话'; return }
  if (!form.confirmed) { run.error = '请先确认这是一次人工并发测试'; return }
  run.error = ''
  run.busy = true
  run.done = false
  run.results = []
  const runId = Date.now().toString(36)
  try {
    if (form.protect && !props.sendApprovalRequired) await enableApproval()
    run.results = await Promise.all(selectedTargets.value.map(async (target, index) => {
      const started = performance.now()
      try {
        const response = await fetch('/api/v1/manual/messages', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            content: form.content.trim(),
            manualKey: `manual-batch-${runId}-${index + 1}`,
            accountKey: props.accountKey,
            threadKey: target.key,
            externalUserId: target.externalUserId,
            displayName: target.name || null,
          }),
        })
        const payload = await response.json().catch(() => ({}))
        if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`)
        return {
          key: target.key, name: target.name || target.key,
          state: payload.state || '已接收', duplicate: !!payload.duplicate,
          elapsed: performance.now() - started, error: '',
        }
      } catch (error) {
        return {
          key: target.key, name: target.name || target.key,
          state: '失败', duplicate: false,
          elapsed: performance.now() - started, error: error?.message || '录入失败',
        }
      }
    }))
    run.done = true
    emit('done')
  } catch (error) {
    run.error = error?.message || '批量录入失败'
  } finally {
    run.busy = false
  }
}
</script>

<template>
  <div class="modal-backdrop" @click.self="close">
    <section class="modal manual-batch-modal">
      <header>
        <div>
          <h2>批量录入到多个会话</h2>
          <p>选择多个真实会话，同时写入同一条人工消息；用于观察并发到达时的业务处理。</p>
        </div>
        <button class="icon-button" :disabled="run.busy" @click="close"><X :size="17" /></button>
      </header>

      <div class="manual-batch-toolbar">
        <span>选择录入对象 <b>{{ selectedCount }}</b> / {{ usable.length }}</span>
        <button class="text-button" :disabled="run.busy || !usable.length" @click="toggleAll">{{ allSelected ? '取消全选' : '全选可用会话' }}</button>
      </div>

      <div class="manual-target-list">
        <label v-for="conversation in candidates" :key="conversation.key" class="manual-target" :class="{ disabled: !conversation.externalUserId }">
          <input type="checkbox" :checked="selected.has(conversation.key)" :disabled="run.busy || !conversation.externalUserId" @change="toggle(conversation.key)" />
          <span class="manual-target-avatar"><UserRound :size="15" /></span>
          <span class="manual-target-copy">
            <strong>{{ conversation.name || '待确认聊天对象' }}</strong>
            <small>{{ conversation.externalUserId || '缺少外部身份，不能做集成测试' }}</small>
          </span>
          <span v-if="!conversation.externalUserId" class="manual-target-disabled">不可用</span>
        </label>
        <div v-if="!candidates.length" class="manual-empty">当前没有可录入的会话。</div>
      </div>

      <label class="manual-content">消息正文<textarea v-model="form.content" rows="3" :disabled="run.busy" placeholder="所有选中会话使用同一条内容"></textarea></label>

      <div class="manual-batch-warning">
        <AlertCircle :size="15" />
        <div>
          <p>这会向所选真实会话写入 inbound 人工消息，并触发智能回复处理。若自动发送已开启，可能向客户发出回复。</p>
          <label class="checkbox-row"><input v-model="form.protect" type="checkbox" :disabled="run.busy" />测试期间开启发送审核，避免自动发送</label>
          <p class="manual-batch-muted" v-if="form.protect">开启后会保持审核状态；测试结束后请在工作台顶部恢复原来的发送审核设置。</p>
          <p class="manual-batch-muted" v-if="!engineRunning">当前工作流未运行，消息会先进入缓冲区；启动工作流后才会处理。</p>
        </div>
      </div>

      <label class="checkbox-row manual-confirm"><input v-model="form.confirmed" type="checkbox" :disabled="run.busy" />我确认这是人工并发测试，并理解可能产生真实业务处理</label>
      <p v-if="run.error" class="form-error">{{ run.error }}</p>

      <div v-if="run.results.length" class="manual-results">
        <div v-for="result in run.results" :key="result.key" class="manual-result">
          <span class="manual-result-name">{{ result.name }}</span>
          <span :class="{ bad: result.error }">{{ result.error || (result.duplicate ? '已存在' : result.state) }}</span>
          <time>{{ Math.round(result.elapsed) }} ms</time>
        </div>
      </div>

      <footer>
        <button class="secondary-button" :disabled="run.busy" @click="close">关闭</button>
        <button class="primary-button" :disabled="run.busy || !selectedCount || !form.confirmed" @click="send">
          <CheckCircle2 :size="14" />{{ run.busy ? '正在同时录入…' : `同时录入 ${selectedCount || ''} 条` }}
        </button>
      </footer>
    </section>
  </div>
</template>
