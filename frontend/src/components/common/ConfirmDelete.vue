<script setup lang="ts">
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger, DialogFooter, DialogClose } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'
defineProps<{ action: string; disabled?: boolean }>()
defineEmits<{ confirm: [] }>()
</script>
<template>
  <Dialog>
    <DialogTrigger as-child><slot name="trigger" /></DialogTrigger>
    <DialogContent>
      <DialogHeader><DialogTitle>{{ action }}</DialogTitle><DialogDescription><slot /></DialogDescription></DialogHeader>
      <DialogFooter>
        <DialogClose as-child><Button variant="outline">取消</Button></DialogClose>
        <DialogClose as-child><Button variant="destructive" :disabled="disabled" @click="$emit('confirm')">{{ action }}</Button></DialogClose>
      </DialogFooter>
    </DialogContent>
  </Dialog>
</template>
