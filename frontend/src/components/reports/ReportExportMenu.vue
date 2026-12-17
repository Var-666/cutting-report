<script setup lang="ts">
import type { ExportFormat } from '@/types/api'

import type { ChangeEvent } from '@/types/api'

import AppIcon from '@/components/common/AppIcon.vue'

defineProps({ disabled: Boolean, loading: Boolean })
const emit = defineEmits<{ select: [format: ExportFormat] }>()

function select(event: ChangeEvent) {
  const format = event.target.value
  event.target.value = ''
  if (format === 'html' || format === 'pdf') emit('select', format)
}
</script>

<template>
  <div class="report-export-menu" :class="{ 'is-disabled': disabled || loading }">
    <AppIcon name="download" size="15" tone="current" />
    <AppSelect class="report-export-menu__select" aria-label="导出报表" :disabled="disabled || loading" value="" @change="select">
      <option value="" disabled>{{ loading ? '正在导出…' : '导出报表' }}</option>
      <option value="html">导出 HTML</option>
      <option value="pdf">下载 PDF</option>
    </AppSelect>
  </div>
</template>

<style scoped>
.report-export-menu { position:relative; width:100%; min-width:0; height:var(--control-height); }
.report-export-menu > .app-icon { position:absolute; top:50%; left:var(--space-3); z-index:2; pointer-events:none; transform:translateY(-50%); }
.report-export-menu__select { width:100%; height:100%; }
.report-export-menu :deep(.n-base-selection) { --n-height:var(--control-height)!important; }
.report-export-menu :deep(.n-base-selection-label) { padding-left:calc(var(--space-3) + var(--space-6)); border-radius:var(--control-radius); font-size:var(--font-auxiliary); font-weight:700; }
.report-export-menu.is-disabled { cursor:wait; opacity:.6; }
</style>
