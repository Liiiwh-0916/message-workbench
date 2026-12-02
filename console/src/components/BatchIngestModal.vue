<script setup>
import { computed, reactive } from 'vue'
import { Activity, AlertCircle, CheckCircle2, X } from 'lucide-vue-next'

const props = defineProps({ engineRunning: { type: Boolean, default: false } })
const emit = defineEmits(['close', 'done'])
const form = reactive({
  count: 50,
  concurrency: 5,
  conversations: 5,
  prefix: '并发测试',
  delayMs: 0,
})
const run = reactive({
  running: false,
  done: 0,
  success: 0,
  duplicates: 0,
  failed: 0,
  elapsedMs: 0,
  latencies: [],
  errors: [],
  stopped: false,
})
let cancelRequested = false

const progress = computed(() => form.count > 0 ? Math.min(100, Math.round((run.done / form.count) * 100)) : 0)
const throughput = computed(() => run.elapsedMs > 0 ? (run.done / (run.elapsedMs / 1000)) : 0)
function percentile(values, p) {
  if (!values.length) return null
  const sorted = [...values].sort((a, b) => a - b)
  return sorted[Math.min(sorted.length - 1, Math.ceil(sorted.length * p) - 1)]
}
const p50 = computed(() => percentile(run.latencies, 0.5))
const p95 = computed(() => percentile(run.latencies, 0.95))
const elapsedText = computed(() => `${(run.elapsedMs / 1000).toFixed(2)} s`)
const numberText = (value) => value == null ? '—' : `${Math.round(value)} ms`

function normalize(value, min, max) { return Math.min(max, Math.max(min, Number(value) || min)) }
function sleep(ms) { return new Promise((resolve) => setTimeout(resolve, ms)) }

async function sendOne(index, runId) {
  const started = performance.now()
  const response = await fetch('/api/v1/synthetic/messages', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      content: `${form.prefix.trim() || '并发测试'} #${index + 1}`,
      testKey: `batch-${runId}-${index + 1}`,
      conversationKey: `console_lab/batch-${runId}/${index % form.conversations}`,
      userKey: `console_operator/${index % form.conversations}`,
      batchMode: true,
    }),
  })
  const payload = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(payload.detail || `HTTP ${response.status}`)
  return { latency: performance.now() - started, duplicate: !!payload.duplicate }
}

async function start() {
  form.count = normalize(form.count, 1, 500)
  form.concurrency = normalize(form.concurrency, 1, 50)
  form.conversations = normalize(form.conversations, 1, 100)
  form.delayMs = normalize(form.delayMs, 0, 2000)
  Object.assign(run, {
    running: true, done: 0, success: 0, duplicates: 0, failed: 0,
    elapsedMs: 0, latencies: [], errors: [], stopped: false,
  })
  cancelRequested = false
  const startedAt = performance.now()
  const runId = Date.now().toString(36)
  let next = 0
  const worker = async () => {
    while (!cancelRequested) {
      const index = next++
      if (index >= form.count) return
      try {
        const result = await sendOne(index, runId)
        run.done += 1
        run.latencies.push(result.latency)
        if (result.duplicate) run.duplicates += 1
        else run.success += 1
      } catch (error) {
        run.done += 1
        run.failed += 1
        if (run.errors.length < 3) run.errors.push(error?.message || '请求失败')
      }
      if (form.delayMs > 0 && !cancelRequested) await sleep(form.delayMs)
    }
  }
  await Promise.all(Array.from({ length: form.concurrency }, worker))
  run.elapsedMs = performance.now() - startedAt
  run.running = false
  run.stopped = cancelRequested
  emit('done')
}

function stop() {
  cancelRequested = true
  run.stopped = true
}
function close() {
  if (run.running) return
  emit('close')
}
</script>

<template>
  <div class="modal-backdrop" @click.self="close">
    <section class="modal batch-modal">
      <header>
        <div>
          <h2>批量录入消息</h2>
          <p>向 console_lab 测试会话并发写入合成消息，不进入真实收件箱，也不会自动发送。</p>
        </div>
        <button class="icon-button" :disabled="run.running" @click="close"><X :size="17" /></button>
      </header>

      <div class="batch-form">
        <label>消息数量<input v-model.number="form.count" type="number" min="1" max="500" :disabled="run.running" /></label>
        <label>并发请求<input v-model.number="form.concurrency" type="number" min="1" max="50" :disabled="run.running" /></label>
        <label>测试会话数<input v-model.number="form.conversations" type="number" min="1" max="100" :disabled="run.running" /></label>
        <label>请求间隔 (ms)<input v-model.number="form.delayMs" type="number" min="0" max="2000" :disabled="run.running" /></label>
        <label class="batch-prefix">消息前缀<input v-model="form.prefix" maxlength="80" :disabled="run.running" /></label>
      </div>

      <div class="batch-warning">
        <AlertCircle :size="15" />
        <span v-if="engineRunning">并发数只控制 HTTP 写入压力；批次处理和 AI 生成仍由工作流异步执行，不代表模型并行度。</span>
        <span v-else>当前工作流已停止：批量消息只会进入缓冲区，不会触发批次处理。启动工作流后再观察完整链路。</span>
      </div>

      <div v-if="run.done || run.running" class="batch-progress">
        <div class="batch-progress-head">
          <span><Activity :size="14" /> 已提交 {{ run.done }} / {{ form.count }}</span>
          <b>{{ progress }}%</b>
        </div>
        <div class="batch-bar"><i :style="{ width: `${progress}%` }"></i></div>
        <div class="batch-metrics">
          <div><span>成功</span><b>{{ run.success }}</b></div>
          <div><span>重复</span><b>{{ run.duplicates }}</b></div>
          <div><span>失败</span><b :class="{ bad: run.failed }">{{ run.failed }}</b></div>
          <div><span>耗时</span><b>{{ run.elapsedMs ? elapsedText : '—' }}</b></div>
          <div><span>吞吐</span><b>{{ run.elapsedMs ? `${throughput.toFixed(1)}/s` : '—' }}</b></div>
          <div><span>P50</span><b>{{ numberText(p50) }}</b></div>
          <div><span>P95</span><b>{{ numberText(p95) }}</b></div>
        </div>
        <p v-if="run.stopped" class="batch-note">已停止发起新请求；已经完成的请求仍会写入测试会话。</p>
        <p v-if="run.errors.length" class="batch-error">最近错误：{{ run.errors.join('；') }}</p>
      </div>

      <footer>
        <button class="secondary-button" :disabled="run.running" @click="close">关闭</button>
        <button v-if="run.running" class="secondary-button" @click="stop">停止发起</button>
        <button class="primary-button" :disabled="run.running" @click="start">
          <CheckCircle2 :size="14" />{{ run.done ? '再次录入' : '开始录入' }}
        </button>
      </footer>
    </section>
  </div>
</template>
