<script setup lang="ts">
import { Spinner } from '@/components/ui/spinner'
import RefreshButton from '@/components/common/RefreshButton.vue'
import { toast } from 'vue-sonner'
import { Button } from '@/components/ui/button'
import { Combobox, ComboboxAnchor, ComboboxInput, ComboboxItem, ComboboxList, ComboboxViewport } from '@/components/ui/combobox'
import { Field, FieldLabel } from '@/components/ui/field'
import { Label } from '@/components/ui/label'
import StatusBadge from '@/components/common/StatusBadge.vue'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import ActionInput from '@/components/common/ActionInput.vue'
import { computed, onBeforeUnmount, watch, watchEffect, reactive, ref } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { getLlmConfiguration, listLlmModels, saveLlmConfiguration } from '@/api/configuration'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'

export interface ModelConfigSummary {
  ready: boolean
  loading: boolean
  activeEnabled: boolean
  activeModel: string
  restartRequired: boolean
  dirty: boolean
}

const emit = defineEmits<{ state: [value: ModelConfigSummary] }>()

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
    message.value = result.models.length ? `已读取 ${result.models.length} 个模型` : '未返回可用模型，可手动输入'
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
const options = computed(() => [...new Set([...models.value, draft.model].filter(Boolean))])

watch(configuration, result => {
  if (!result) return
  Object.assign(draft, { enabled: result.enabled, base_url: result.base_url, model: result.model, api_key: '' })
  if (!saving.value && result.base_url && result.api_key_configured) readModels()
})

watchEffect(() => {
  emit('state', {
    ready: Boolean(configuration.value),
    loading: loading.value,
    activeEnabled: Boolean(configuration.value?.active_enabled),
    activeModel: configuration.value?.active_model ?? '',
    restartRequired: Boolean(configuration.value?.restart_required),
    dirty: dirty.value,
  })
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

function resetDraft() {
  const result = configuration.value
  if (!result) return
  Object.assign(draft, { enabled: result.enabled, base_url: result.base_url, model: result.model, api_key: '' })
  resetSave()
  resetCatalog()
  message.value = ''
}

function changeBaseUrl(value: string) {
  draft.base_url = value
  models.value = []
  message.value = ''
}

onBeforeUnmount(() => controller.abort())
</script>

<template>
  <section class="model-cfg" aria-label="智能分析模型配置" :aria-busy="busy">
    <header class="model-cfg__head">
      <div class="model-cfg__title-col">
        <div class="model-cfg__title-row">
          <h2>智能分析模型</h2>
          <StatusBadge v-if="configuration" :severity="draft.enabled ? 'success' : 'default'">
            {{ draft.enabled ? '已启用' : '未启用' }}
          </StatusBadge>
        </div>
        <div v-if="configuration" class="model-cfg__sub">
          当前生效：<code>{{ configuration.active_enabled ? configuration.active_model || '未配置' : '未启用' }}</code>
        </div>
      </div>

      <Label v-if="configuration" class="model-cfg__switch-wrap cursor-pointer text-[12.5px] font-[550]">
        <span>启用智能分析</span>
        <Switch v-model="draft.enabled" class="model-cfg__switch" :disabled="busy" aria-label="启用智能分析" />
      </Label>
    </header>

    <div v-if="configuration?.restart_required || error" class="model-cfg__alerts">
      <FeedbackAlert v-if="configuration?.restart_required" severity="warning">
        接口地址、密钥或启用状态已变更，需重启 Web 和 Worker 后生效。
      </FeedbackAlert>
      <FeedbackAlert v-if="error" severity="error">
        {{ error }}
        <Button v-if="!configuration" variant="link" size="sm" :disabled="busy" @click="refetch()">重新读取</Button>
      </FeedbackAlert>
    </div>

    <form v-if="configuration" class="model-cfg__form" @submit.prevent="save">
      <Field class="model-cfg__row">
        <FieldLabel class="model-cfg__label" for="llm-base-url">接口地址</FieldLabel>
        <div class="model-cfg__control">
          <Input
            id="llm-base-url"
            class="model-cfg__mono"
            :model-value="draft.base_url"
            :disabled="busy"
            placeholder="https://maas-api.cmhk.com/v1"
            aria-label="模型接口地址"
            @update:model-value="changeBaseUrl(String($event))"
          />
        </div>
      </Field>

      <Field class="model-cfg__row">
        <FieldLabel class="model-cfg__label" for="llm-api-key">接口密钥</FieldLabel>
        <div class="model-cfg__control">
          <ActionInput
            id="llm-api-key"
            v-model="draft.api_key"
            class="model-cfg__mono"
            type="password"
            :disabled="busy"
            autocomplete="new-password"
            :placeholder="configuration.api_key_configured ? '已配置，留空保留原密钥' : '输入对应接口密钥'"
            aria-label="模型接口密钥"
          />
        </div>
      </Field>

      <Field class="model-cfg__row">
        <FieldLabel class="model-cfg__label" for="llm-model-id">分析模型</FieldLabel>
        <div class="model-cfg__control">
          <div class="model-cfg__control--inline">
            <Combobox v-model="draft.model" open-on-click :disabled="busy" class="min-w-0 flex-1"
              :reset-search-term-on-blur="false" :reset-search-term-on-select="false">
              <ComboboxAnchor class="rounded-md border border-input shadow-xs focus-within:border-ring dark:bg-input/30">
                <ComboboxInput id="llm-model-id" v-model="draft.model" class="font-mono text-[12.5px]"
                  :disabled="busy" placeholder="选择或输入模型 ID" aria-label="分析模型" />
              </ComboboxAnchor>
              <ComboboxList v-if="options.length" align="start">
                <ComboboxViewport class="p-1">
                  <ComboboxItem v-for="model in options" :key="model" :value="model" :title="model">
                    <span class="truncate font-mono text-xs">{{ model }}</span>
                  </ComboboxItem>
                </ComboboxViewport>
              </ComboboxList>
            </Combobox>
            <RefreshButton label="刷新模型列表" :loading="catalogLoading" :disabled="busy || !draft.base_url" @click="readModels()" />
          </div>
          <span v-if="message" class="model-cfg__catalog-ok" role="status">{{ message }}</span>
        </div>
      </Field>

      <div class="model-cfg__foot">
        <span class="model-cfg__dirty" :class="{ 'is-show': dirty }">
          {{ dirty ? '有未保存更改' : '' }}
        </span>
        <div class="model-cfg__actions">
          <Button v-if="dirty" variant="outline" size="sm" type="button" :disabled="busy" @click="resetDraft">
            还原
          </Button>
          <Button
            size="sm"
            type="submit"
            class="model-cfg__save"
            :loading="saving"
            :disabled="busy"
          >
            保存配置
          </Button>
        </div>
      </div>
    </form>

    <div v-else-if="loading" class="model-cfg__loading" role="status"><Spinner aria-hidden="true" class="mr-2 inline-block" />正在读取模型配置…</div>
  </section>
</template>

<style scoped>
.model-cfg {
  background: var(--card);
  border: 1px solid var(--surface-edge, var(--border));
  border-radius: var(--surface-radius);
  box-shadow: var(--surface-shadow, 0 1px 2px rgb(0 0 0 / 0.04));
  overflow: hidden;
}

.model-cfg__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 16px;
  padding: clamp(16px, 1.2cqi, 22px) clamp(20px, 1.55cqi, 28px);
  border-bottom: 1px solid var(--border);
}

.model-cfg__title-col {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}

.model-cfg__title-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.model-cfg__title-row h2 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--foreground);
}

.model-cfg__sub {
  font-size: 12px;
  color: var(--muted-foreground);
}

.model-cfg__sub code {
  font-family: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, monospace;
  font-size: 11.5px;
  color: var(--foreground);
  overflow-wrap: anywhere;
}

/* 高对比开关：浅/深色下 ON/OFF 与轨道轮廓均清晰可辨 */
.model-cfg__switch-wrap :deep([data-slot="switch"]) {
  box-sizing: border-box;
  width: 38px;
  height: 22px;
  padding: 2px;
  border: 0;
  border-radius: 999px;
  background: light-dark(#d4d4d8, #3f3f46);
  box-shadow: none;
  justify-content: flex-start;
}

.model-cfg__switch-wrap :deep([data-slot="switch"][data-state="checked"]) {
  background: light-dark(#18181b, #2dd4bf);
}

.model-cfg__switch-wrap :deep([data-slot="switch-thumb"]) {
  width: 18px;
  height: 18px;
  border-radius: 999px;
  background: light-dark(#ffffff, #d4d4d8);
  box-shadow: 0 1px 2px rgb(0 0 0 / 0.22);
  /* Tailwind v4 uses individual `translate` property; clear it so it doesn't stack with `transform`. */
  translate: none;
  transform: translateX(0);
}

.model-cfg__switch-wrap :deep([data-slot="switch"][data-state="checked"] [data-slot="switch-thumb"]) {
  background: light-dark(#ffffff, #0f172a);
  transform: translateX(16px);
}

.model-cfg__catalog-ok {
  display: inline-block;
  margin-top: 6px;
  font-size: 11.5px;
  color: light-dark(#047857, #6ee7b7);
}

.model-cfg__alerts {
  display: grid;
  gap: 8px;
  padding: 12px 20px 0;
}

.model-cfg__row {
  display: grid;
  grid-template-columns: clamp(180px, 13cqi, 240px) minmax(0, 1fr);
  align-items: center;
  gap: var(--surface-gap);
  padding: clamp(15px, 1.15cqi, 20px) clamp(20px, 1.55cqi, 28px);
}

.model-cfg__row + .model-cfg__row {
  border-top: 1px solid var(--border);
}

.model-cfg__label {
  font-size: clamp(13px, 0.85cqi, 14px);
  font-weight: 560;
  color: var(--foreground);
}

.model-cfg__control {
  max-width: clamp(520px, 42cqi, 720px);
  min-width: 0;
}

.model-cfg__control--inline {
  display: flex;
  align-items: center;
  gap: 8px;
}

.model-cfg__control--inline :deep([data-slot="combobox-input-wrapper"]) {
  height: calc(var(--control-height-md) - 2px);
  border: 0;
}

.model-cfg__mono {
  font-family: ui-monospace, "SF Mono", "JetBrains Mono", Menlo, monospace;
  font-size: 12.5px;
}

.model-cfg__foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: clamp(12px, 1cqi, 16px) clamp(20px, 1.55cqi, 28px);
  border-top: 1px solid var(--border);
  background: var(--muted);
  background: color-mix(in srgb, var(--muted) 45%, transparent);
}

.model-cfg__dirty {
  font-size: 12px;
  color: transparent;
}

.model-cfg__dirty.is-show {
  color: light-dark(#b45309, #fbbf24);
  font-weight: 550;
}

.model-cfg__actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.model-cfg__save {
  background: var(--foreground);
  border-color: var(--foreground);
  color: var(--background);
}

.model-cfg__save:hover:not(:disabled) {
  background: var(--foreground);
  opacity: 0.88;
}

.model-cfg__loading {
  padding: 28px 20px;
  font-size: 13px;
  color: var(--muted-foreground);
}

@media (max-width: 720px) {
  .model-cfg__row {
    grid-template-columns: 1fr;
    gap: 8px;
  }

  .model-cfg__control--inline {
    flex-wrap: wrap;
  }
}
</style>
