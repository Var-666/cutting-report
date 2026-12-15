<script setup lang="ts">
import { computed } from 'vue'
import { deviceSelection } from '../state/devices'

defineProps<{ extendedQuery?: boolean }>()
const lineName = computed(() => deviceSelection.items.find(line => line.id === deviceSelection.id)?.name)
</script>

<template>
  <div class="production-report production-main">
    <header class="report-hero report-hero--query" :class="{ 'report-hero--extended-query': extendedQuery }">
      <div class="report-hero-copy"><h1><span>{{ lineName }}</span><span>生产报表</span></h1></div>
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
