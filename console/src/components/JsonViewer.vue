<script setup>
import { computed, ref } from 'vue'
import { Check, Clipboard, Code2 } from 'lucide-vue-next'

const props = defineProps({ raw: { type: [Object, String, Array, Number, Boolean], default: null } })
const pretty = ref(true)
const copied = ref(false)
const text = computed(() => {
  if (props.raw === null || props.raw === undefined) return ''
  if (typeof props.raw === 'string') return props.raw
  return JSON.stringify(props.raw, null, pretty.value ? 2 : 0)
})
const highlighted = computed(() => highlight(text.value))
function escapeHtml(value) {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}
function highlight(value) {
  if (!value) return '<span class="json-empty">没有可展示的数据</span>'
  return escapeHtml(value).replace(
    /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*"\s*:)|("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*")|\b(true|false)\b|\b(null)\b|(-?\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)/g,
    (match, key, string, bool, nil, number) => {
      if (key) return `<span class="json-key">${key}</span>`
      if (string) return `<span class="json-string">${string}</span>`
      if (bool) return `<span class="json-bool">${bool}</span>`
      if (nil) return `<span class="json-null">${nil}</span>`
      if (number) return `<span class="json-number">${number}</span>`
      return match
    },
  )
}
async function copyJson() {
  try {
    await navigator.clipboard.writeText(text.value)
  } catch {
    const area = document.createElement('textarea')
    area.value = text.value
    document.body.appendChild(area)
    area.select()
    document.execCommand('copy')
    area.remove()
  }
  copied.value = true
  setTimeout(() => { copied.value = false }, 1200)
}
</script>

<template>
  <div class="json-viewer">
    <div class="json-toolbar">
      <button :class="{ active: !pretty }" @click="pretty = false"><Code2 :size="13" />紧凑</button>
      <button :class="{ active: pretty }" @click="pretty = true"><Code2 :size="13" />格式化</button>
      <button @click="copyJson"><Check v-if="copied" :size="13" /><Clipboard v-else :size="13" />{{ copied ? '已复制' : '复制' }}</button>
    </div>
    <div class="json-scroll"><pre v-html="highlighted"></pre></div>
  </div>
</template>
