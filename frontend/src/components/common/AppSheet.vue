<script setup lang="ts">
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetFooter } from '@/components/ui/sheet'
withDefaults(defineProps<{
  modelValue: boolean; width: string; title: string; closable?: boolean; dismissOutside?: boolean; dismissEscape?: boolean
}>(), { dismissOutside: true, dismissEscape: true, closable: true })
defineEmits<{ 'update:modelValue': [open: boolean]; closeAutoFocus: [event: Event] }>()
</script>
<template>
  <Sheet :open="modelValue" @update:open="$emit('update:modelValue', $event)">
    <SheetContent class="gap-0 bg-card sm:max-w-none" :style="{ width, maxWidth: '100vw' }" :aria-describedby="undefined" :show-close-button="closable"
      @close-auto-focus="$emit('closeAutoFocus', $event)"
      @interact-outside="!dismissOutside && $event.preventDefault()" @escape-key-down="!dismissEscape && $event.preventDefault()">
      <SheetHeader class="border-b bg-card pr-12"><SheetTitle>{{ title }}</SheetTitle></SheetHeader>
      <div class="min-h-0 flex-1 overflow-auto p-4"><slot /></div>
      <SheetFooter v-if="$slots.footer" class="flex-row justify-end border-t bg-muted/50"><slot name="footer" /></SheetFooter>
    </SheetContent>
  </Sheet>
</template>
