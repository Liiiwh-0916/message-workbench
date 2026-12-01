<script setup>
import { Activity, Inbox, MessageSquare, Settings } from 'lucide-vue-next'
defineProps({ view: { type: String, default: 'inbox' }, running: { type: Boolean, default: false } })
defineEmits(['navigate'])
</script>

<template>
  <aside class="app-sidebar">
    <div class="sidebar-logo" title="消息工作台"><Inbox :size="20" /></div>
    <nav class="sidebar-nav">
      <button :class="{ active: view === 'inbox' }" title="业务工作台" @click="$emit('navigate', 'inbox')">
        <MessageSquare :size="19" />
      </button>
      <button :class="{ active: view === 'diagnostics' }" title="诊断中心" @click="$emit('navigate', 'diagnostics')">
        <Activity :size="19" />
      </button>
      <button :class="{ active: view === 'setup' }" title="系统装配" @click="$emit('navigate', 'setup')">
        <Settings :size="19" />
      </button>
    </nav>
    <div class="sidebar-foot"><span class="connection-dot" :class="{ live: running }" /></div>
  </aside>
</template>
