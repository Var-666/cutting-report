<script setup lang="ts">
import { X } from '@lucide/vue'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
defineProps<{ severity?: string; closable?: boolean; disabled?: boolean }>()
defineEmits<{ close: [] }>()
</script>
<template>
  <Badge variant="secondary" :class="{
    'bg-muted text-muted-foreground': !severity || severity === 'default',
    'bg-emerald-500/10 text-emerald-800 dark:text-emerald-300': severity === 'success',
    'bg-amber-500/10 text-amber-800 dark:text-amber-300': severity === 'warning',
    'bg-red-500/10 text-red-700 dark:text-red-300': severity === 'error',
    'bg-blue-500/10 text-blue-700 dark:text-blue-300': severity === 'info',
  }">
    <slot /><Button v-if="closable" variant="ghost" size="icon-xs" :disabled="disabled" aria-label="移除" @click="$emit('close')"><X /></Button>
  </Badge>
</template>
