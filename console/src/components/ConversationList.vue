<script setup>
import { ListPlus, MessageSquare, PenLine, Search, X } from 'lucide-vue-next'
import { replyStatus } from '../lib/status.js'

defineProps({
  conversations: { type: Array, default: () => [] },
  selectedKey: { type: String, default: null },
  search: { type: String, default: '' },
  filter: { type: String, default: 'all' },
})
defineEmits(['select', 'manual', 'batch-manual', 'update:search', 'update:filter'])
</script>

<template>
  <aside class="conversation-panel">
    <div class="conversation-head">
      <div><h2>会话</h2><span>{{ conversations.length }}</span></div>
      <div class="conversation-head-actions">
        <button class="icon-button" title="录入消息" @click="$emit('manual')"><PenLine :size="17" /></button>
        <button class="icon-button" title="批量录入多个会话" @click="$emit('batch-manual')"><ListPlus :size="17" /></button>
      </div>
    </div>
    <div class="search-wrap">
      <Search :size="15" />
      <input :value="search" placeholder="搜索姓名或消息" @input="$emit('update:search', $event.target.value)" />
      <button v-if="search" class="clear-search" @click="$emit('update:search', '')"><X :size="13" /></button>
    </div>
    <div class="filter-row">
      <button :class="{ active: filter === 'all' }" @click="$emit('update:filter', 'all')">全部</button>
      <button :class="{ active: filter === 'pending' }" @click="$emit('update:filter', 'pending')">待处理</button>
      <button :class="{ active: filter === 'exception' }" @click="$emit('update:filter', 'exception')">异常</button>
    </div>
    <div class="conversation-list">
      <button
        v-for="c in conversations" :key="c.key" class="conversation-item"
        :class="{ active: c.key === selectedKey }" @click="$emit('select', c.key)"
      >
        <span class="avatar">{{ c.name ? c.name.slice(0, 1) : '?' }}</span>
        <span class="conversation-copy">
          <span class="conversation-row"><strong dir="auto">{{ c.name || '待确认聊天对象' }}</strong><time>{{ c.time }}</time></span>
          <span class="conversation-preview" dir="auto">{{ c.lastContent || '暂无消息' }}</span>
          <span class="conversation-row meta">
            <span class="state-dot" :class="replyStatus(c.latestReply).tone"></span>
            <span>{{ c.pendingObserved ? '待确认' : (c.latestReply ? replyStatus(c.latestReply).label : '已观察') }}</span>
            <span v-if="c.unread" class="pending-count">{{ c.unread }}</span>
          </span>
        </span>
      </button>
      <div v-if="!conversations.length" class="empty-list"><MessageSquare :size="22" /><span>暂无会话</span></div>
    </div>
    <p class="list-note">未识别身份不会按姓名合并；技术记录在诊断中心。</p>
  </aside>
</template>
