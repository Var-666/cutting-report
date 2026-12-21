<script setup lang="ts">
import { CircleAlert, CircleCheck, Info, TriangleAlert } from '@lucide/vue'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
defineProps<{ title?: string; severity?: string }>()
</script>
<template>
  <Alert :variant="severity === 'error' ? 'destructive' : 'default'" :role="severity === 'error' ? 'alert' : 'status'">
    <CircleAlert v-if="severity === 'error'" />
    <TriangleAlert v-else-if="severity === 'warning'" class="text-amber-600" />
    <CircleCheck v-else-if="severity === 'success'" class="text-emerald-600" />
    <Info v-else />
    <AlertTitle v-if="title">{{ title }}</AlertTitle>
    <AlertDescription v-if="$slots.default"><slot /></AlertDescription>
  </Alert>
</template>
