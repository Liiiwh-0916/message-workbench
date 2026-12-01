<script setup>
import { computed, reactive, watch } from 'vue'
import { AlertCircle, Check, RefreshCw, Save, UserRound, BriefcaseBusiness, Settings2 } from 'lucide-vue-next'

const props = defineProps({
  options: { type: Object, default: () => ({ personas: [], businesses: [], channels: [] }) },
  profile: { type: Object, default: null },
  accountKey: { type: String, default: '—' },
  currentUserId: { type: String, default: '' },
  currentConversationId: { type: String, default: '' },
  effective: { type: Object, default: null },
  loading: { type: Boolean, default: false },
  error: { type: String, default: '' },
  busy: { type: Boolean, default: false },
})
const emit = defineEmits(['refresh', 'save', 'apply'])
const form = reactive({ personaId: '', promptVersion: '', businessId: '', businessVersionId: '', channelId: '' })

const selectedPersona = computed(() => props.options.personas.find((p) => p.id === form.personaId) || null)
const selectedBusiness = computed(() => props.options.businesses.find((b) => b.id === form.businessId) || null)
const versions = computed(() => selectedPersona.value?.versions || [])
const businessVersions = computed(() => selectedBusiness.value?.versions || [])
const channels = computed(() => props.options.channels || [])
const isConfigured = computed(() => !!props.profile?.personaId)
const bindingLabel = computed(() => !isConfigured.value ? '未装配' : (props.profile?.businessVersionId ? '业务已绑定' : '仅人设'))
const effectiveMatches = computed(() => !!props.effective && !!props.profile
  && String(props.profile.personaId) === String(props.effective.personaId)
  && String(props.profile.businessVersionId || '') === String(props.effective.businessVersionId || ''))

watch(() => props.profile, (value) => {
  form.personaId = value?.personaId ? String(value.personaId) : (props.options.personas[0]?.id || '')
  form.promptVersion = value?.promptVersion ? String(value.promptVersion) : (versions.value[0]?.id || '')
  const business = props.options.businesses?.find((b) => (b.versions || []).some((v) => String(v.id) === String(value?.businessVersionId)))
  form.businessId = business?.id || ''
  form.businessVersionId = value?.businessVersionId ? String(value.businessVersionId) : ''
  form.channelId = value?.channelId ? String(value.channelId) : ''
}, { immediate: true })

watch(() => props.options, () => {
  if (!form.personaId && props.options.personas?.length) {
    form.personaId = props.options.personas[0].id
    form.promptVersion = props.options.personas[0].versions?.[0]?.id || ''
  }
}, { immediate: true })

watch(selectedPersona, (persona) => {
  if (!persona) return
  if (!persona.versions.some((v) => v.id === form.promptVersion)) {
    form.promptVersion = persona.versions?.[0]?.id || ''
  }
})

watch(selectedBusiness, (business) => {
  if (!business) { form.businessVersionId = ''; return }
  if (!business.versions.some((v) => v.id === form.businessVersionId)) {
    form.businessVersionId = business.versions?.[0]?.id || ''
  }
})

function submit() {
  emit('save', {
    personaId: form.personaId,
    promptVersion: form.promptVersion,
    businessVersionId: form.businessVersionId || null,
    channelId: form.channelId || null,
  })
}
</script>

<template>
  <section class="setup-layout">
    <header class="setup-head">
      <div>
        <h2>系统装配</h2>
        <p>只选择智能对话系统里已经配置好的人设、业务和渠道，不在工作台重复维护边界。</p>
      </div>
      <button class="secondary-button" :disabled="loading" @click="$emit('refresh')"><RefreshCw :size="15" />重新读取</button>
    </header>

    <div v-if="error" class="setup-alert"><AlertCircle :size="16" /><span>{{ error }}</span></div>

    <div class="setup-simple-grid">
      <section class="setup-panel">
        <header><span><UserRound :size="16" />选择装配</span><b>{{ accountKey }}</b></header>
        <div class="setup-body">
          <label>博主人设
            <select v-model="form.personaId">
              <option v-for="p in options.personas" :key="p.id" :value="p.id">{{ p.name }}</option>
            </select>
          </label>
          <label>人设版本
            <select v-model="form.promptVersion">
              <option v-for="v in versions" :key="v.id" :value="v.id">v{{ v.versionNo }} · {{ v.nickname }}</option>
            </select>
          </label>
          <label>业务
            <select v-model="form.businessId">
              <option value="">不绑定业务</option>
              <option v-for="b in options.businesses" :key="b.id" :value="b.id">{{ b.name }}</option>
            </select>
          </label>
          <label>业务版本
            <select v-model="form.businessVersionId" :disabled="!form.businessId">
              <option value="">不绑定业务版本</option>
              <option v-for="v in businessVersions" :key="v.id" :value="v.id">v{{ v.versionNo }} · {{ v.displayName }}</option>
            </select>
          </label>
          <label>承接渠道
            <select v-model="form.channelId" :disabled="!form.businessVersionId">
              <option value="">未选择渠道</option>
              <option v-for="c in channels" :key="c.id" :value="c.id">{{ c.name }}</option>
            </select>
          </label>
          <div v-if="form.businessVersionId && !channels.length" class="setup-warning">
            <AlertCircle :size="15" /><span>该业务没有已启用的承接渠道，请先在智能对话系统里配置渠道。</span>
          </div>
          <p class="setup-hint">人设背景、说话边界、业务事实和禁止声明都由智能对话系统维护，工作台只保存引用。</p>
          <button class="primary-button full" :disabled="busy || !form.personaId || !form.promptVersion" @click="submit"><Save :size="15" />保存装配</button>
        </div>
      </section>

      <section class="setup-panel">
        <header><span><Settings2 :size="16" />当前生效</span><b>{{ bindingLabel }}</b></header>
        <div class="setup-body">
          <dl v-if="profile" class="setup-summary">
            <div><dt>Persona</dt><dd>{{ profile.personaId }} / {{ profile.promptVersion }}</dd></div>
            <div><dt>Business</dt><dd>{{ profile.businessVersionId || '未绑定' }}</dd></div>
            <div><dt>Channel</dt><dd>{{ profile.channelId || '未绑定' }}</dd></div>
            <div><dt>Updated</dt><dd>{{ profile.updatedAt || '—' }}</dd></div>
          </dl>
          <p v-else class="setup-hint">尚未保存装配。</p>

          <div v-if="effective" class="setup-effective">
            <span class="setup-effective-title">当前会话实际生效</span>
            <div><b>Persona</b><span>{{ effective.personaId }} / {{ effective.promptVersion }}</span></div>
            <div><b>Business</b><span>{{ effective.businessVersionId || '未绑定' }}</span></div>
            <div><b>Channel</b><span>{{ (effective.channelIds || []).join(', ') || '未绑定' }}</span></div>
            <em v-if="effectiveMatches">与装配一致</em>
            <em v-else class="mismatch">尚未应用当前装配</em>
          </div>

          <button class="secondary-button full" :disabled="busy || !isConfigured || !currentUserId || !currentConversationId" @click="$emit('apply')">应用到当前会话</button>
          <small v-if="!currentUserId || !currentConversationId" class="setup-hint">先在业务工作台选择已有回复的会话</small>
          <p class="setup-hint"><Check :size="14" />保存只影响新会话；已有会话需要单独应用。</p>
        </div>
      </section>
    </div>
  </section>
</template>
