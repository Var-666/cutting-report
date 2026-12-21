<script setup lang="ts">
import AppDialog from '@/components/common/AppDialog.vue'

defineProps<{ title: string; inline?: boolean }>()
const show = defineModel<boolean>('show', { required: true })
</script>

<template>
  <slot v-if="inline" />
  <AppDialog v-else v-model="show" :title="title"
    style="width:min(760px, var(--overlay-width-limit))" :content-style="{ maxHeight: 'var(--dialog-body-limit)', overflowY: 'auto' }">
    <slot />
  </AppDialog>
</template>
