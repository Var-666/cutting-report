<script setup lang="ts">
import { NModal } from 'naive-ui'

defineProps<{ title: string; inline?: boolean }>()
const show = defineModel<boolean>('show', { required: true })
</script>

<template>
  <slot v-if="inline" />
  <NModal v-else v-model:show="show" preset="card" :title="title" :aria-label="title"
    style="width:min(760px, var(--overlay-width-limit))" :content-style="{ maxHeight: 'var(--dialog-body-limit)', overflowY: 'auto' }">
    <slot />
  </NModal>
</template>
