<script setup>
import { ShieldCheck, X } from 'lucide-vue-next'
defineProps({
  conversation: { type: Object, default: null },
  rows: { type: Array, default: () => [] },
  draft: { type: Object, default: null },
  draftStatus: { type: Object, default: null },
})
defineEmits(['close'])
</script>

<template>
  <aside class="details-panel">
    <div class="details-head"><h2>会话详情</h2><button class="icon-button" @click="$emit('close')"><X :size="17" /></button></div>
    <div class="details-scroll">
      <template v-if="conversation">
        <dl class="detail-list">
          <div v-for="[label, value] in rows" :key="label"><dt>{{ label }}</dt><dd>{{ value }}</dd></div>
        </dl>
        <div v-if="draft" class="details-draft">
          <span>当前草稿</span><p dir="auto">{{ draft.content }}</p><b :class="draftStatus?.tone">{{ draftStatus?.label }}</b>
        </div>
        <p class="details-note"><ShieldCheck :size="15" />发送前复核授权、停联与队列状态；技术链路在诊断中心。</p>
      </template>
      <div v-else class="empty-list">选择会话后查看详情。</div>
    </div>
  </aside>
</template>
