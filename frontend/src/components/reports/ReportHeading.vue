<script setup lang="ts">
import cutting from '@/assets/laser-cutter.webp'
import welding from '@/assets/welding-arm.webp'
import drawings from '@/assets/engineering-drawing.webp'

const illustrations = { cutting, welding, drawings }
defineProps<{ kind: keyof typeof illustrations; lineName?: string }>()
</script>

<template>
  <div class="report-hero-copy flex min-w-0 items-center gap-3">
    <img :src="illustrations[kind]" alt="" width="400" height="223"
      class="h-11 w-16 shrink-0 rounded-lg object-contain p-1 max-sm:hidden" />
    <h1 class="page-heading__title min-w-0">
      <span v-if="lineName" class="mb-0.5 block text-xs font-medium"
        :class="kind === 'welding' ? 'text-orange-800 dark:text-orange-300' : 'text-primary'">{{ lineName }}</span>
      <slot />
    </h1>
  </div>
</template>
