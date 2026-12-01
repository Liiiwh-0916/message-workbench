<script setup>
import { ref } from 'vue'
import { AlertCircle, CheckCircle2, ChevronDown, Circle, Clock3 } from 'lucide-vue-next'
import { logDescription, logLabel } from '../lib/diagnostics.js'
defineProps({ nodes: { type: Array, default: () => [] } })
const expanded = ref(new Set())
function iconFor(tone) {
  if (tone === 'ok') return CheckCircle2
  if (tone === 'bad' || tone === 'warn') return AlertCircle
  if (tone === 'wait') return Clock3
  return Circle
}
function toggle(index) {
  const next = new Set(expanded.value)
  if (next.has(index)) next.delete(index)
  else next.add(index)
  expanded.value = next
}
</script>

<template>
  <aside class="diag-chain-panel">
    <header>处理链路 <span>{{ nodes.length }}</span></header>
    <div class="diag-chain-list">
      <div v-for="(node, index) in nodes" :key="index" class="chain-node" :class="node.tone">
        <div class="chain-rail"><component :is="iconFor(node.tone)" :size="16" /><span v-if="index < nodes.length - 1"></span></div>
        <div class="chain-content">
          <button class="chain-main" @click="node.logs?.length && toggle(index)">
            <span class="chain-title">{{ node.title }}</span>
            <span v-if="node.duration" class="chain-duration">{{ node.duration }}</span>
            <ChevronDown v-if="node.logs?.length" :size="14" :class="{ rotated: expanded.has(index) }" />
          </button>
          <p v-if="node.reason" class="chain-reason">{{ node.reason }}</p>
          <div v-if="expanded.has(index)" class="chain-logs">
            <div v-for="(log, i) in node.logs" :key="i"><b>{{ logLabel(log.kind) }}</b><span>{{ logDescription(log) }}</span></div>
          </div>
        </div>
      </div>
      <div v-if="!nodes.length" class="diag-empty">没有可展示的处理链路</div>
    </div>
  </aside>
</template>
