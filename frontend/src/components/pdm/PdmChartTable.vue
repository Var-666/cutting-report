<script setup lang="ts">
import { shallowRef } from 'vue'
import AppDialog from '@/components/common/AppDialog.vue'
import PdmCompletionChart from './PdmCompletionChart.vue'
import PdmSummaryTable from './PdmSummaryTable.vue'
import type { PdmPanelData } from '../../utils/pdmReport'

defineProps<{ panel: PdmPanelData }>()
const openDetail = shallowRef(false)
</script>

<template>
  <div class="min-w-0 p-4">
    <PdmCompletionChart :table="panel.table" opens-details @open-details="openDetail = true" />
    <AppDialog :model-value="openDetail" :title="`${panel.table.scope_label} · 全部明细`"
      :style="{ width: 'min(940px, var(--overlay-width-compact))' }"
      :content-style="{ maxHeight: 'var(--dialog-body-limit)', overflowY: 'auto' }" @update:model-value="openDetail = $event">
      <PdmSummaryTable v-if="openDetail" :table="panel.table" :start-date="panel.filters.startDate"
        :end-date="panel.filters.endDate" queried />
    </AppDialog>
  </div>
</template>
