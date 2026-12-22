<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import NumberField from '@/components/common/NumberField.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import type { DatabaseMonitor, DatabaseMonitorInput } from '@/api/generated/types.gen'
import { ref, watch } from 'vue'

const open = defineModel<boolean>('open', { required: true })
const props = defineProps<{
  target: DatabaseMonitor | null
  busy: boolean
  error: string
}>()
const emit = defineEmits<{ save: [payload: { input: DatabaseMonitorInput; id?: string }] }>()

const name = ref('')
const ip = ref('')
const port = ref<number | null>(null)
const localError = ref('')

watch(open, shown => {
  if (!shown) return
  name.value = props.target?.name ?? ''
  ip.value = props.target?.ip ?? ''
  port.value = props.target?.port ?? 1433
  localError.value = ''
})

function submit() {
  if (props.busy) return
  if (!name.value.trim() || !ip.value.trim() || port.value === null) {
    localError.value = '请填写名称、IP 地址和端口'
    return
  }
  localError.value = ''
  emit('save', {
    id: props.target?.monitor_id,
    input: {
      name: name.value.trim(),
      ip: ip.value.trim(),
      port: port.value,
      enabled: props.target?.enabled ?? true,
    },
  })
}
</script>

<template>
  <AppDialog
    :model-value="open"
    :title="target ? '编辑监控目标' : '添加监控目标'"
    :closable="!busy"
    :dismiss-outside="false"
    :dismiss-escape="!busy"
    @update:model-value="val => { open = val }"
  >
    <form id="db-monitor-editor-form" class="space-y-4" @submit.prevent="submit">
      <Field v-slot="{ controlId }">
        <FieldLabel :for="controlId">名称</FieldLabel>
        <Input :id="controlId" v-model="name" :disabled="busy" placeholder="例如：老 ERP 库" />
      </Field>
      <div class="grid grid-cols-[minmax(0,1fr)_110px] gap-3">
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">IP 地址</FieldLabel>
          <Input :id="controlId" v-model="ip" class="system-code" :disabled="busy" placeholder="10.0.0.99" autocomplete="off" />
        </Field>
        <Field v-slot="{ controlId }">
          <FieldLabel :for="controlId">端口</FieldLabel>
          <NumberField :id="controlId" v-model="port" class="system-code" :disabled="busy" :min="1" :max="65535" />
        </Field>
      </div>
      <p v-if="localError || error" class="text-xs text-destructive" role="alert">{{ localError || error }}</p>
    </form>
    <template #footer>
      <div class="flex justify-end gap-2">
        <Button variant="outline" :disabled="busy" @click="open = false">取消</Button>
        <Button type="submit" form="db-monitor-editor-form" :loading="busy" :disabled="busy" class="bg-foreground text-background hover:bg-foreground/90">保存监控</Button>
      </div>
    </template>
  </AppDialog>
</template>
