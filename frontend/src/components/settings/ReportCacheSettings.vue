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
  <section class="report-cache-settings" aria-labelledby="report-cache-heading" :aria-busy="loading || saving">
    <header><h3 id="report-cache-heading">统计缓存与刷新</h3><span>切割、焊接、能耗、PDM 共用</span></header>
    <p v-if="loading" role="status">正在读取全局配置…</p>
    <form v-if="draft" @submit.prevent="save">
      <FieldGroup class="report-cache-fields">
        <Field v-for="field in fields" :key="field.key" v-slot="{ controlId }">
          <FieldLabel :for="controlId">{{ field.label }}</FieldLabel>
          <NumberField :id="controlId" :model-value="draft[field.key]" :disabled="saving" :min="field.min" :max="2147483647"
            :aria-label="field.label" @update:model-value="value => update(field.key, value)" />
        </Field>
      </FieldGroup>
      <p>当期、历史有效期填 0 时分别沿用 300 秒、86400 秒；查询缓存填 0 表示关闭。页面缓存统一为 5 分钟，并受结果有效期限制。</p>
      <div class="report-cache-actions"><span>保存后新操作自动采用新规则，在途操作使用原配置。</span>
        <Button type="submit" :loading="saving" :disabled="!dirty || saving">保存全局配置</Button>
      </div>
    </form>
    <FeedbackAlert v-if="error" severity="error" title="统计缓存配置操作失败" role="alert">{{ error }}<Button size="sm" variant="outline" v-if="loadError" :loading="loading" @click="refetch()">重试</Button></FeedbackAlert>
    <FeedbackAlert v-if="message" severity="success" role="status">{{ message }}</FeedbackAlert>
  </section>
</template>

<style scoped>
.report-cache-settings { display:grid; gap:var(--space-4); padding:var(--space-6); border:var(--border-width) solid var(--theme-border-color); border-radius:var(--card-radius); background:rgb(var(--container-bg-color)); }
header, .report-cache-actions { display:flex; align-items:center; justify-content:space-between; gap:var(--space-4); flex-wrap:wrap; }
h3 { margin:0; font-size:var(--font-section-title); }
header > span, p, .report-cache-actions > span { margin:0; color:var(--text-color-3); font-size:var(--font-auxiliary); }
form { display:grid; gap:var(--space-4); }
.report-cache-fields { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:var(--space-4); }
[data-slot="field"] { display:grid; gap:var(--space-2); font-size:var(--font-control); }
@media (max-width:900px) { .report-cache-fields { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@media (max-width:540px) { .report-cache-settings { padding:var(--space-4); } .report-cache-fields { grid-template-columns:minmax(0,1fr); } }
</style>
