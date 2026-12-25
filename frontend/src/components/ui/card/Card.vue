<script setup lang="ts">
import type { HTMLAttributes } from "vue"
import { cn } from "@/lib/utils"

const props = defineProps<{
  class?: HTMLAttributes["class"]
}>()
</script>

<template>
  <div
    data-slot="card"
    :class="
      cn(
        'bg-card text-card-foreground flex flex-col gap-[var(--surface-gap)] rounded-[var(--surface-radius)] border border-[var(--surface-edge)] py-[var(--surface-padding)]',
        props.class,
      )
    "
  >
    <slot />
  </div>
</template>
