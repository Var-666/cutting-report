<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{ title: string; icon?: Component }>()
</script>

<template>
  <header class="page-heading min-h-12">
    <div class="flex min-w-0 flex-wrap items-center gap-3">
      <slot name="illustration">
        <span v-if="icon" class="grid size-10 shrink-0 place-items-center rounded-xl bg-primary/10 text-primary">
          <component :is="icon" class="size-5" aria-hidden="true" />
        </span>
      </slot>
      <h1 class="page-heading__title">{{ title }}</h1>
      <slot name="status" />
    </div>
    <div v-if="$slots.actions" class="page-heading__actions"><slot name="actions" /></div>
  </header>
</template>
