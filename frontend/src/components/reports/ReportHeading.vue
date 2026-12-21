<script setup lang="ts">
import { ChartColumn, DraftingCompass, Factory } from '@lucide/vue'

const icons = { cutting: ChartColumn, welding: Factory, drawings: DraftingCompass }
defineProps<{ kind: keyof typeof icons; lineName?: string }>()
</script>

<template>
  <div class="report-hero-copy flex min-w-0 items-center gap-3">
    <span class="grid size-10 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
      <component :is="icons[kind]" class="size-5" aria-hidden="true" />
    </span>
    <h1 class="page-heading__title min-w-0">
      <span v-if="lineName" class="mb-0.5 block text-xs font-medium text-muted-foreground">{{ lineName }}</span>
      <slot />
    </h1>
  </div>
</template>
