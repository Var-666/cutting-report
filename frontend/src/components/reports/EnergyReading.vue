<script setup lang="ts">
import { Button } from '@/components/ui/button'
import { Popover, PopoverTrigger, PopoverContent } from '@/components/ui/popover'
import { onDeactivated, ref, useId } from 'vue'

defineProps<{ label: string; value: string; evidence?: string | null }>()
const open = ref(false)
const evidenceId = useId()

function closeOnEscape(event: KeyboardEvent) {
  if (!open.value) return
  event.stopPropagation()
  open.value = false
}

function closeOnBlur(event: FocusEvent) {
  // Selecting the popover text may blur the trigger without focusing another control.
  if (event.relatedTarget) open.value = false
}

onDeactivated(() => { open.value = false })
</script>

<template>
  <Popover v-if="evidence" v-model:open="open">
    <PopoverTrigger as-child>
      <Button variant="link" size="sm" type="button" class="energy-reading" :aria-label="`${label} ${value}，查看读数依据`"
        :aria-description="evidence" :aria-expanded="open" :aria-controls="open ? evidenceId : undefined"
        @blur="closeOnBlur" @keydown.esc="closeOnEscape">{{ value }}</Button>
    </PopoverTrigger>
    <PopoverContent @open-auto-focus.prevent>
    <div :id="evidenceId" class="energy-reading__evidence">{{ evidence }}</div>
  </PopoverContent></Popover>
  <span v-else>{{ value }}</span>
</template>

<style scoped>
.energy-reading {
  min-inline-size: var(--inline-action-size);
  min-block-size: var(--inline-action-size);
  padding: 0;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: end;
  text-decoration: underline dotted;
  text-underline-offset: 3px;
  cursor: pointer;
}
.energy-reading:focus-visible { outline: var(--focus-ring-width) solid currentColor; outline-offset: var(--focus-offset-tight); border-radius: var(--focus-radius); }
.energy-reading__evidence { max-inline-size: 300px; white-space: normal; overflow-wrap: anywhere; }
</style>
