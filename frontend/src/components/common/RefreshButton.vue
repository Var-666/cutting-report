<script setup lang="ts">
import { RefreshCw } from '@lucide/vue'
import { Button } from '@/components/ui/button'

defineProps<{ label: string; loading?: boolean; disabled?: boolean }>()
</script>

<template>
  <Button
    size="icon-sm"
    variant="ghost"
    :aria-label="label"
    :title="label"
    :loading="loading"
    :disabled="disabled"
  >
    <RefreshCw v-if="!loading" class="size-4" aria-hidden="true" />
  </Button>
</template>
