<script setup lang="ts">
import { ref } from 'vue'
import { Eye, EyeOff, Search, X } from '@lucide/vue'
import { Input } from '@/components/ui/input'
import { InputGroup, InputGroupAddon, InputGroupButton, InputGroupInput } from '@/components/ui/input-group'
import { Button } from '@/components/ui/button'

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
  <div v-if="type === 'password'" class="relative min-w-0">
    <Input :model-value="model ?? ''" @update:model-value="model = String($event)" v-bind="$attrs" class="pr-9" :type="visible ? 'text' : 'password'" :disabled="disabled" />
    <Button :aria-pressed="visible" variant="ghost" size="icon-xs" class="absolute top-1/2 right-1.5 size-7 -translate-y-1/2 text-muted-foreground [&_svg]:size-4"
      :disabled="disabled" :aria-label="visible ? '隐藏密码' : '显示密码'" @click="visible = !visible">
      <EyeOff v-if="visible" /><Eye v-else />
    </Button>
  </div>
  <InputGroup v-else :data-disabled="disabled">
    <InputGroupInput v-bind="$attrs" :model-value="model ?? ''" :disabled="disabled" :type="type"
      @update:model-value="model = String($event)" />
    <InputGroupAddon><Search aria-hidden="true" /></InputGroupAddon>
    <InputGroupAddon v-if="model" align="inline-end">
      <InputGroupButton type="button" size="icon-xs" aria-label="清空" :disabled="disabled" @click="clear">
        <X class="size-4" />
      </InputGroupButton>
    </InputGroupAddon>
  </InputGroup>
</template>
