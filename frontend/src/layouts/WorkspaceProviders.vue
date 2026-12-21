<script setup lang="ts">
import { provide, shallowRef } from 'vue'
import { Toaster } from 'vue-sonner'
import 'vue-sonner/style.css'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import ConfirmDelete from '@/components/common/ConfirmDelete.vue'
import { Button } from '@/components/ui/button'
import { useThemeStore } from '@/store/modules/theme'
import { confirmationKey, type Confirmation } from '@/composables/useConfirm'

const pending = shallowRef<Confirmation>()
provide(confirmationKey, pending)
const theme = useThemeStore()
</script>
<template>
  <slot />
  <Toaster :theme="theme.darkMode ? 'dark' : 'light'" />
  <ConfirmDelete v-if="pending?.type === 'error'" open :title="pending.title" :action="pending.positiveText || '确认'"
    :cancel-text="pending.negativeText" @confirm="pending?.finish(true)" @update:open="!$event && pending?.finish(false)">
    {{ pending.content }}
  </ConfirmDelete>
  <Dialog v-else-if="pending" open @update:open="!$event && pending?.finish(false)">
    <DialogContent :show-close-button="pending.closable !== false" @interact-outside="!pending?.maskClosable && $event.preventDefault()">
      <DialogHeader>
        <DialogTitle>{{ pending.title || '请确认操作' }}</DialogTitle>
        <DialogDescription>{{ pending.content }}</DialogDescription>
      </DialogHeader>
      <DialogFooter>
        <Button variant="outline" @click="pending.finish(false)">{{ pending.negativeText || '取消' }}</Button>
        <Button @click="pending.finish(true)">{{ pending.positiveText || '确认' }}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
