<script setup lang="ts">
import { Field, FieldGroup, FieldLabel } from '@/components/ui/field'
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import NumberField from '@/components/common/NumberField.vue'
import type { ReportCacheConfiguration } from '@/api/generated/types.gen'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import { getReportCacheConfiguration, saveReportCacheConfiguration } from '@/api/configuration'
import { useUnsavedChanges } from '@/composables/useUnsavedChanges'

const fields = [
  { key: 'current_seconds', label: '当期统计有效期（秒）', min: 0 },
  { key: 'history_seconds', label: '历史统计有效期（秒）', min: 0 },
  { key: 'query_seconds', label: '服务端查询缓存（秒）', min: 0 },
  { key: 'refresh_seconds', label: '后台刷新周期（秒）', min: 30 },
] as const
const draft = ref<ReportCacheConfiguration | null>(null)
const controller = new AbortController()
const { data: saved, isFetching: loading, error: loadError, refetch } = useQuery({
  queryKey: ['settings', 'report-cache'],
  queryFn: ({ signal }) => getReportCacheConfiguration(signal),
}, queryClient)
const message = ref('')
const { mutate, isPending: saving, error: saveError } = useMutation({
  mutationKey: ['settings', 'report-cache'],
  mutationFn: (submitted: ReportCacheConfiguration) => saveReportCacheConfiguration(submitted, controller.signal),
  onSuccess: async result => {
    if (controller.signal.aborted) return
    message.value = result.message
    await refetch()
  },
}, queryClient)
const error = computed(() => (saveError.value ?? loadError.value)?.message)
const dirty = computed(() => JSON.stringify(draft.value) !== JSON.stringify(saved.value ?? null))
watch(saved, (value, previous) => {
  if (value && (!previous || saving.value || JSON.stringify(draft.value) === JSON.stringify(previous))) draft.value = { ...value }
}, { immediate: true })
useUnsavedChanges(dirty, '离开将丢弃尚未保存的统计缓存配置。', saving)
function update(key: keyof ReportCacheConfiguration, value: number | null) {
  if (draft.value && value !== null) { draft.value[key] = value; message.value = '' }
}
function save() {
  if (!draft.value || saving.value || !dirty.value) return
  message.value = ''
  mutate({ ...draft.value })
}
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <section class="cache-settings-card overflow-hidden rounded-[var(--surface-radius)] border border-border bg-card" aria-labelledby="report-cache-heading" :aria-busy="loading || saving">
    <header class="flex flex-wrap items-center justify-between gap-3 border-b border-border px-5 py-3.5">
      <div>
        <h3 id="report-cache-heading" class="m-0 text-[14px] font-semibold tracking-[-0.01em] text-foreground">统计缓存与刷新</h3>
      </div>
      <Button
        type="submit"
        form="report-cache-form"
        size="sm"
        class="bg-foreground text-background hover:bg-foreground/90 disabled:opacity-40"
        :loading="saving"
        :disabled="!dirty || saving"
      >
        保存全局配置
      </Button>
    </header>
    <p v-if="loading" role="status" class="px-5 py-4 text-xs text-muted-foreground">正在读取全局配置…</p>
    <form v-if="draft" id="report-cache-form" class="px-5 py-4" @submit.prevent="save">
      <FieldGroup class="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
        <Field v-for="field in fields" :key="field.key" v-slot="{ controlId }" class="grid gap-1.5">
          <FieldLabel :for="controlId" class="text-[11.5px] font-medium text-muted-foreground">{{ field.label }}</FieldLabel>
          <NumberField :id="controlId" :model-value="draft[field.key]" :disabled="saving" :min="field.min" :max="2147483647"
            :aria-label="field.label" @update:model-value="value => update(field.key, value)" />
        </Field>
      </FieldGroup>
      <p class="mt-3 text-[11.5px] text-muted-foreground">页面缓存统一为 5 分钟并受结果有效期限制；保存后新操作自动采用新规则。</p>
    </form>
    <div v-if="error || message" class="space-y-2 border-t border-border px-5 py-3">
      <FeedbackAlert v-if="error" severity="error" title="统计缓存配置操作失败" role="alert">{{ error }}<Button size="sm" variant="outline" v-if="loadError" :loading="loading" @click="refetch()">重试</Button></FeedbackAlert>
      <FeedbackAlert v-if="message" severity="success" role="status">{{ message }}</FeedbackAlert>
    </div>
  </section>
</template>

<style scoped>
@container admin-main (min-width: 1520px) {
  .cache-settings-card > header {
    padding: 16px 24px;
  }
  .cache-settings-card > form {
    padding: 20px 24px;
  }
}
</style>
