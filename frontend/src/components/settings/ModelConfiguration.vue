<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import { computed, onBeforeUnmount, watch, reactive, ref } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { getLlmConfiguration, listLlmModels, saveLlmConfiguration } from '@/api/configuration'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'

const controller = new AbortController()
const { signal } = controller
const queryKey = ['settings', 'llm']
const { data: configuration, isFetching: loading, error: loadError, refetch } = useQuery({
  queryKey, queryFn: ({ signal }) => getLlmConfiguration({ signal }),
}, queryClient)
const draft = reactive({ enabled: false, base_url: '', model: '', api_key: '' })
const models = ref<string[]>([])
const message = ref('')
const { mutate: readCatalog, isPending: catalogLoading, error: catalogError, reset: resetCatalog } = useMutation({
  mutationFn: () => listLlmModels({ base_url: draft.base_url, api_key: draft.api_key || undefined }, { signal }),
  onSuccess(result) {
    if (signal.aborted) return
    models.value = result.models
    message.value = result.models.length ? `已读取 ${result.models.length} 个模型，请选择用于智能分析的模型。` : '接口未返回可用模型，可手工输入模型 ID。'
  },
}, queryClient)
const { mutate, isPending: saving, error: saveError, reset: resetSave } = useMutation({
  mutationFn: () => saveLlmConfiguration({ ...draft, api_key: draft.api_key || undefined }, { signal }),
  onSuccess(result) {
    if (signal.aborted) return
    queryClient.setQueryData(queryKey, result)
    toast.success(result.enabled ? '模型配置已保存' : '智能分析配置已保存')
  },
}, queryClient)
const error = computed(() => (loadError.value ?? catalogError.value ?? saveError.value)?.message)
const busy = computed(() => loading.value || saving.value || catalogLoading.value)
const dirty = computed(() => !!configuration.value && (
  draft.enabled !== configuration.value.enabled || draft.base_url !== configuration.value.base_url
  || draft.model !== configuration.value.model || Boolean(draft.api_key)
))
useUnsavedChanges(dirty, '离开将丢弃尚未保存的模型配置。', saving)
const options = computed(() => [...new Set([...models.value, draft.model].filter(Boolean))]
  .map(model => ({ label: model, value: model })))
watch(configuration, result => {
  if (!result) return
  Object.assign(draft, { enabled: result.enabled, base_url: result.base_url, model: result.model, api_key: '' })
  if (!saving.value && result.base_url && result.api_key_configured) readModels()
})

function readModels() {
  resetSave()
  message.value = ''
  readCatalog()
}

function save() {
  if (busy.value || !configuration.value) return
  resetCatalog()
  message.value = ''
  mutate()
}

function changeBaseUrl(value: string) {
  draft.base_url = value
  models.value = []
  message.value = ''
}

onBeforeUnmount(() => controller.abort())
</script>

<template>
  <Card class="model-configuration gap-3 p-4" aria-label="智能分析模型配置" :aria-busy="busy">
    <header class="model-configuration-heading">
      <h2>智能分析模型</h2>
      <span v-if="configuration">当前 Web 模型 <strong>{{ configuration.active_enabled ? configuration.active_model || '未配置' : '未启用' }}</strong></span>
    </header>
    <FeedbackAlert v-if="configuration?.restart_required" severity="warning">
      接口地址、密钥或启用状态有变更，需重启 Web 和 Worker 后连同模型一起生效。
    </FeedbackAlert>
    <FeedbackAlert v-if="error" severity="error">
      {{ error }} <Button variant="link" v-if="!configuration" @click="refetch()" :disabled="busy">重新读取</Button>
    </FeedbackAlert>
    <FeedbackAlert v-if="message" severity="success">{{ message }}</FeedbackAlert>
    <form v-if="configuration" class="model-configuration-form" @submit.prevent="save">
      <Field class="model-endpoint" v-slot="{ controlId }">
        <FieldLabel :for="controlId">接口地址</FieldLabel>
        <Input :id="controlId" :model-value="draft.base_url" @update:model-value="changeBaseUrl(String($event))" :disabled="busy" placeholder="https://maas-api.cmhk.com/v1" aria-label="模型接口地址" />
      </Field>
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">接口密钥</FieldLabel>
        <ActionInput :id="controlId" v-model="draft.api_key" type="password" :disabled="busy" autocomplete="new-password"
          :placeholder="configuration.api_key_configured ? '已配置，留空保留原密钥' : '输入对应接口密钥'" aria-label="模型接口密钥" />
      </Field>
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">分析模型</FieldLabel>
        <Input :id="controlId" v-model="draft.model" list="model-options" :disabled="busy"
          placeholder="选择或输入模型 ID" aria-label="分析模型" />
        <datalist id="model-options"><option v-for="option in options" :key="option.value" :value="option.value" /></datalist>
      </Field>
      <div class="model-configuration-actions">
        <FieldLabel class="model-enabled"><Switch v-model="draft.enabled" :disabled="busy" aria-label="启用智能分析" /><span>启用智能分析</span></FieldLabel>
        <Button variant="outline" size="sm" type="button" @click="readModels()" :loading="catalogLoading" :disabled="busy || !draft.base_url">刷新模型列表</Button>
        <Button size="sm" type="submit" :loading="saving" :disabled="busy">保存配置</Button>
      </div>
    </form>
    <p v-else-if="loading" role="status">正在读取模型配置…</p>
  </Card>
</template>

<style scoped>
.model-configuration-heading { display:flex; align-items:center; flex-wrap:wrap; justify-content:space-between; gap:var(--space-2) var(--space-4);  }
.model-configuration-heading h2 { margin:0; font-size:var(--font-section-title); font-weight:600; }
.model-configuration-heading > span { color:var(--text-color-2); font-size:var(--font-auxiliary); }
.model-configuration-heading strong { margin-left:var(--space-2); color:var(--text-color-1); overflow-wrap:anywhere; }
.model-configuration-form { display:grid; grid-template-columns:minmax(260px,1.3fr) repeat(2,minmax(var(--settings-field-min-width),1fr)); align-items:end; gap:var(--space-3); }
.model-configuration-form > [data-slot="field"] { min-width:0; }
.model-configuration-form .model-enabled { margin-right:auto; display:flex; align-items:center; gap:var(--space-2); }
.model-configuration-form .model-enabled > span { margin:0; }
.model-configuration-actions { grid-column:1/-1; display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; gap:var(--space-2); }
@media(max-width:900px) { .model-configuration-form { grid-template-columns:repeat(2,minmax(0,1fr)); }.model-endpoint { grid-column:1/-1; } }
@media(max-width:560px) { .model-configuration-form { grid-template-columns:minmax(0,1fr); } }
</style>
