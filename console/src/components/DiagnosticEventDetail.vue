<script setup>
import { computed } from 'vue'
import { ChevronDown } from 'lucide-vue-next'
import JsonViewer from './JsonViewer.vue'
import { conclusion, confidenceText, dedupeText, logDescription, logLabel, providerText, reasonText, riskReasonText, sourceLabel, stateLabel, deliveryLabel, sendLabel } from '../lib/diagnostics.js'

const props = defineProps({
  event: { type: Object, default: null },
  batch: { type: Object, default: null },
  reply: { type: Object, default: null },
  risks: { type: Array, default: () => [] },
  logs: { type: Array, default: () => [] },
})
const emit = defineEmits(['open-batch'])
const verdict = computed(() => conclusion(props.event, props.batch, props.reply, props.risks))
function timeOf(value) {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false })
}
const relatedLogs = computed(() => {
  const id = props.event?.event_id
  if (!id) return props.logs.slice(-8)
  const byEvent = props.logs.filter((l) => JSON.stringify(l).includes(id))
  return (byEvent.length ? byEvent : props.logs.slice(-8)).slice(-12)
})
</script>

<template>
  <section v-if="event" class="diag-detail-panel">
    <div class="diag-detail-scroll">
      <div class="diag-reading">
        <section class="diagnosis-module diagnosis-head">
          <div class="diagnosis-context">
            <span class="verdict-dot" :class="verdict.tone"></span>
            <span>{{ sourceLabel(event.source) }}</span>
            <span>·</span>
            <span>{{ timeOf(event.updated_at || event.observedAt) }}</span>
          </div>
          <h2 class="diagnosis-title">{{ verdict.title }}</h2>
          <p class="diagnosis-reason">{{ verdict.detail }}</p>
          <div class="diagnosis-next"><span>下一步</span><p>{{ verdict.next }}</p></div>
        </section>

        <section class="diagnosis-module diagnosis-messages">
          <h3>消息内容</h3>
          <div class="messages-surface">
            <div class="message-block"><span>用户消息</span><p dir="auto">{{ event.content || '（无正文）' }}</p></div>
            <div class="message-block"><span>AI 回复</span><p dir="auto">{{ reply?.content || '尚未生成回复' }}</p></div>
          </div>
        </section>

        <details class="diag-tech-details">
          <summary><span><b>技术详情</b><small>批次、身份、日志与原始数据</small></span><ChevronDown :size="17" /></summary>
          <div class="tech-details-body">
            <dl class="diag-key-grid">
              <div><dt>处理状态</dt><dd>{{ stateLabel(event.state) }}</dd></div>
              <div><dt>交付状态</dt><dd>{{ deliveryLabel(reply?.delivery_state) }}</dd></div>
              <div><dt>发送状态</dt><dd>{{ sendLabel(reply?.send_status) }}</dd></div>
              <div><dt>异常环节</dt><dd>{{ verdict.stage || '—' }}</dd></div>
              <div><dt>身份识别</dt><dd>{{ event.externalUserId ? '已绑定外层身份' : '未确认' }}</dd></div>
              <div><dt>关键时间</dt><dd>{{ timeOf(event.updated_at || event.observedAt) }}</dd></div>
            </dl>

            <details>
              <summary>批次详情</summary>
              <dl v-if="batch" class="diag-key-grid">
                <div><dt>批次状态</dt><dd>{{ stateLabel(batch.state) }}</dd></div>
                <div><dt>模型服务</dt><dd>{{ providerText(batch.provider_status) }}</dd></div>
                <div><dt>耗时</dt><dd>{{ batch.latency_ms != null ? `${Math.round(batch.latency_ms)} ms` : '—' }}</dd></div>
                <div><dt>原因</dt><dd>{{ reasonText(batch.reason) }}</dd></div>
              </dl>
              <p v-else class="diag-empty-inline">尚未进入批次处理</p>
              <button v-if="batch" class="diag-jump" @click="emit('open-batch')">在开发者工具查看批次记录</button>
            </details>

            <details>
              <summary>去重详情</summary>
              <dl v-if="event.dedupe" class="diag-key-grid">
                <div><dt>策略</dt><dd>{{ dedupeText(event.dedupe.strategy) }}</dd></div>
                <div><dt>稳定</dt><dd>{{ event.dedupe.stable ? '是' : '否' }}</dd></div>
                <div><dt>不确定</dt><dd>{{ event.dedupe.uncertain ? '是' : '否' }}</dd></div>
              </dl>
              <p v-else class="diag-empty-inline">没有去重记录</p>
            </details>

            <details>
              <summary>身份识别</summary>
              <dl class="diag-key-grid">
                <div><dt>外层身份</dt><dd>{{ event.externalUserId || '未记录' }}</dd></div>
                <div><dt>识别置信度</dt><dd>{{ confidenceText(event.identityConfidence) }}</dd></div>
              </dl>
            </details>

            <details>
              <summary>风控详情</summary>
              <template v-if="risks.length">
                <div v-for="risk in risks" :key="risk.risk_id || risk.reason" class="diag-risk-row">
                  <b>{{ risk.allowed ? '放行' : '拦截' }}</b><span>{{ riskReasonText(risk.reason) }}</span>
                  <em>{{ risk.requires_manual ? '需要人工处理' : '无需人工' }}</em>
                </div>
              </template>
              <p v-else class="diag-empty-inline">没有风控记录</p>
            </details>

            <details>
              <summary>关联日志（{{ relatedLogs.length }}）</summary>
              <div class="diag-log-list">
                <div v-for="(log, i) in relatedLogs" :key="i"><time>{{ timeOf(log.at) }}</time><b>{{ logLabel(log.kind) }}</b><span>{{ logDescription(log) }}</span></div>
              </div>
            </details>

            <details>
              <summary>原始 JSON</summary>
              <JsonViewer :raw="event" />
            </details>
          </div>
        </details>
      </div>
    </div>
  </section>
  <section v-else class="diag-detail-panel diag-empty">选择一条事件查看诊断结论。</section>
</template>
