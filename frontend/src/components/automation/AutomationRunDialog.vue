<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { previewAutomationSchedule } from '@/api/automation'
import type { ManualRunPreview } from '@/api/generated/types.gen'
import AppDialog from '@/components/common/AppDialog.vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import { Button } from '@/components/ui/button'
import { getDevices } from '@/state/deviceContext'
import { formatDeviceDisplay } from '@/utils/deviceDisplay'
import { toError } from '@/utils/errors'

const props = defineProps<{ scheduleId: string; reportLabels: Record<string, string>; running: boolean }>()
const emit = defineEmits<{ close: []; confirm: [preview: ManualRunPreview] }>()
const preview = ref<ManualRunPreview>()
const error = ref('')
const controller = new AbortController()
const devices = computed(() => preview.value?.device_ids.map(id =>
  getDevices().find(device => device.id === id)?.name || formatDeviceDisplay(id),
).join('、'))

// Keep the server's local clock and timezone, including midnight at the end of a shift.
const period = computed(() => {
  const item = preview.value
  if (!item) return ''
  if (item.query_start && item.query_end) {
    return [item.query_start, item.query_end].map(value => value.slice(0, 16).replace('T', ' ')).join(' 至 ')
  }
  return item.report_type === 'leadership' ? item.report_date.slice(0, 7) : item.report_date
})

async function loadPreview() {
  error.value = ''
  try {
    preview.value = await previewAutomationSchedule(props.scheduleId, controller.signal)
  } catch (caught) {
    if (!controller.signal.aborted) error.value = toError(caught).message
  }
}

function submit() {
  if (!preview.value || props.running) return
  emit('confirm', preview.value)
  emit('close')
}

onMounted(loadPreview)
onBeforeUnmount(() => controller.abort())
</script>

<template>
  <AppDialog :model-value="true" title="确认发送报表" style="width:min(36rem, var(--overlay-width-limit))"
    @update:model-value="open => { if (!open) emit('close') }">
    <FeedbackAlert v-if="error" severity="error" title="无法获取发送范围">{{ error }}</FeedbackAlert>
    <div v-else-if="preview" class="grid gap-4 text-sm">
      <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-3 leading-6 [overflow-wrap:anywhere]">
        <dt class="text-muted-foreground">推送计划</dt>
        <dd class="font-semibold">{{ preview.name }}</dd>
        <dt class="text-muted-foreground">报表类型</dt>
        <dd>{{ reportLabels[preview.query_start ? 'comprehensive' : preview.report_type] }}</dd>
        <dt class="text-muted-foreground">统计区间</dt>
        <dd class="tabular-nums">{{ period }} <span class="text-xs text-muted-foreground">（{{ preview.timezone }}）</span></dd>
        <dt class="text-muted-foreground">统计设备</dt>
        <dd>{{ devices }}</dd>
        <dt class="text-muted-foreground">收件人</dt>
        <dd><ul class="max-h-36 overflow-y-auto"><li v-for="address in preview.recipients" :key="address">{{ address }}</li></ul></dd>
      </dl>
      <FeedbackAlert v-if="running" severity="warning">该计划正在执行，请在计划卡片查看进度。</FeedbackAlert>
      <FeedbackAlert v-else-if="!preview.enabled" severity="warning">本次仅发送一次，自动推送计划仍保持暂停。</FeedbackAlert>
      <p v-else class="text-muted-foreground">报表生成后将自动发送至以上邮箱。</p>
    </div>
    <p v-else role="status" class="text-sm text-muted-foreground">正在核对统计范围和收件人…</p>
    <template #footer>
      <Button variant="outline" @click="emit('close')">取消</Button>
      <Button v-if="error" @click="loadPreview">重新读取</Button>
      <Button v-else-if="preview" :disabled="running" @click="submit">确认发送给 {{ preview.recipients.length }} 人</Button>
    </template>
  </AppDialog>
</template>
