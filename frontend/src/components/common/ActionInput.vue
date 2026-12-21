<script setup lang="ts">
import { ref } from 'vue'
import { Eye, EyeOff, X } from '@lucide/vue'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'

defineOptions({ inheritAttrs: false })
const props = defineProps<{ type?: string; disabled?: boolean }>()
const model = defineModel<string | null>()
const emit = defineEmits<{ clear: [] }>()
const visible = ref(false)
function activate(event: MouseEvent) {
  if (props.type === 'password') visible.value = !visible.value
  else {
    const control = event.currentTarget as HTMLElement
    control.parentElement?.querySelector('input')?.focus({ preventScroll: true })
    model.value = ''
    emit('clear')
  }
}
</script>
<template>
  <div class="relative min-w-0">
    <Input :model-value="model ?? ''" @update:model-value="model = String($event)" v-bind="$attrs" class="pr-9" :type="visible ? 'text' : type" :disabled="disabled" />
    <Button :aria-pressed="type === 'password' ? visible : undefined" v-if="type === 'password' || model" variant="ghost" size="icon-xs" class="absolute top-1/2 right-1.5 size-7 -translate-y-1/2 text-muted-foreground [&_svg]:size-4"
      :disabled="disabled" :aria-label="type === 'password' ? visible ? '隐藏密码' : '显示密码' : '清空'" @click="activate">
      <X v-if="type !== 'password'" /><EyeOff v-else-if="visible" /><Eye v-else />
    </Button>
  </div>
</template>
