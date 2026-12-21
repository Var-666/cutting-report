<script setup lang="ts">
import type { CSSProperties } from 'vue'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'

defineOptions({ inheritAttrs: false })
withDefaults(defineProps<{
  modelValue: boolean; title?: string; dismissOutside?: boolean; dismissEscape?: boolean
  closable?: boolean; contentStyle?: CSSProperties; label?: string
}>(), { dismissOutside: true, dismissEscape: true, closable: true })
defineEmits<{ 'update:modelValue': [open: boolean] }>()
</script>
<template>
  <Dialog :open="modelValue" @update:open="$emit('update:modelValue', $event)">
    <DialogContent v-bind="$attrs" :aria-describedby="undefined" :show-close-button="!!title && closable"
      class="max-h-[95dvh] overflow-auto sm:max-w-[calc(100vw-2rem)]" :class="!title && 'w-fit border-none bg-transparent p-0 shadow-none'"
      @interact-outside="!dismissOutside && $event.preventDefault()" @escape-key-down="!dismissEscape && $event.preventDefault()">
      <DialogHeader v-if="title" class="pr-7"><DialogTitle>{{ title }}</DialogTitle></DialogHeader>
      <DialogTitle v-else class="sr-only">{{ label }}</DialogTitle>
      <div class="min-w-0" :style="contentStyle"><slot /></div>
      <DialogFooter v-if="$slots.footer"><slot name="footer" /></DialogFooter>
    </DialogContent>
  </Dialog>
</template>
