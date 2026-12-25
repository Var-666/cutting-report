<script setup lang="ts">
import { ref } from 'vue'
import { Eye, EyeOff, Search, X } from '@lucide/vue'
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from '@/components/ui/input-group'

defineOptions({ inheritAttrs: false })
defineProps<{ type?: string; disabled?: boolean }>()
const model = defineModel<string | null>()
const emit = defineEmits<{ clear: [] }>()
const visible = ref(false)
function clear(event: MouseEvent) {
  const button = event.currentTarget as HTMLElement
  button.closest('[data-slot="input-group"]')?.querySelector('input')?.focus({ preventScroll: true })
  model.value = ''
  emit('clear')
}
</script>
<template>
  <InputGroup :data-disabled="disabled">
    <InputGroupInput v-bind="$attrs" :model-value="model ?? ''" :disabled="disabled"
      :type="type === 'password' && visible ? 'text' : type" @update:model-value="model = String($event)" />
    <InputGroupAddon v-if="type === 'password'" align="inline-end">
      <InputGroupButton type="button" size="icon-xs" class="size-7" :aria-pressed="visible"
        :disabled="disabled" :aria-label="visible ? '隐藏密码' : '显示密码'" @click="visible = !visible">
        <EyeOff v-if="visible" /><Eye v-else />
      </InputGroupButton>
    </InputGroupAddon>
    <InputGroupAddon v-else><Search aria-hidden="true" /></InputGroupAddon>
    <InputGroupAddon v-if="type !== 'password' && model" align="inline-end">
      <InputGroupButton type="button" size="icon-xs" aria-label="清空" :disabled="disabled" @click="clear">
        <X class="size-4" />
      </InputGroupButton>
    </InputGroupAddon>
  </InputGroup>
</template>
