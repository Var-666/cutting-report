<script setup lang="ts">
import ReportHeading from '@/components/reports/ReportHeading.vue'
import { computed } from 'vue'
import { deviceSelection } from '@/state/devices'

defineProps<{ title?: string; extendedQuery?: boolean }>()
const line = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id))
</script>

<template>
  <div class="production-report production-main">
    <header class="report-hero report-hero--query" :class="{ 'report-hero--extended-query': extendedQuery }">
      <ReportHeading :kind="line?.type === 'welding' ? 'welding' : 'cutting'" :line-name="line?.name">{{ title ?? '生产报表' }}</ReportHeading>
      <slot name="header" />
    </header>
    <slot name="feedback" />
    <slot name="metrics" />
    <slot name="trends" />
    <slot name="details" />
    <slot name="monthly" />
    <slot name="analysis" />
  </div>
</template>
