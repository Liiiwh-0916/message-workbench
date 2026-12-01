<script setup>
import { Check, LoaderCircle, PenLine, Sparkles } from 'lucide-vue-next'
defineProps({
  draft: { type: Object, default: null },
  status: { type: Object, default: null },
  nextAction: { type: Object, default: null },
  busy: { type: Boolean, default: false },
  generating: { type: Boolean, default: false },
  idleText: { type: String, default: '当前无待处理任务' },
})
defineEmits(['action', 'manual', 'release', 'reject'])
</script>

<template>
  <section class="reply-composer">
    <div v-if="draft" class="composer-draft">
      <div class="composer-draft-head">
        <span class="draft-title"><Sparkles :size="16" />AI 回复草稿</span>
        <span class="draft-status" :class="status?.tone">{{ status?.label }}</span>
      </div>
      <p dir="auto">{{ draft.content || '（无正文）' }}</p>
      <span class="draft-note">{{ draft.delivery_state === 'CONFIRMED' ? '已交付' : '尚未进入真实聊天记录' }}</span>
    </div>
    <div v-else-if="generating" class="composer-idle">
      <LoaderCircle :size="16" class="spinning" /><span>正在生成回复…</span>
    </div>
    <div v-else class="composer-idle">
      <Check :size="16" /><span>{{ idleText }}</span>
    </div>

    <div class="composer-actions">
      <button class="secondary-button" @click="$emit('manual')"><PenLine :size="15" />录入消息</button>
      <div v-if="nextAction" class="next-action">
        <span>{{ nextAction.detail }}</span>
        <button v-if="nextAction.kind === 'verify'" class="text-button quiet-danger" @click="$emit('release')">已确认未发送</button>
        <button v-if="nextAction.kind === 'approve'" class="text-button quiet-danger" @click="$emit('reject')">退回</button>
        <button class="primary-button" :disabled="busy || nextAction.disabled" @click="$emit('action', nextAction)">
          <component :is="nextAction.icon" :size="15" :class="{ spinning: nextAction.icon === LoaderCircle }" />{{ nextAction.label }}
        </button>
      </div>
    </div>
  </section>
</template>
