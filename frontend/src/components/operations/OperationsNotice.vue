<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '../../api/queryClient'
import { useDocumentVisibility } from '@vueuse/core'
import { NButton } from 'naive-ui'
import { computed, watch } from 'vue'
import { useRouter } from 'vue-router'
import { operations } from '../../api/operations'
import AppIcon from '@/components/common/AppIcon.vue'

const router = useRouter()
const visibility = useDocumentVisibility()
const enabled = computed(() => visibility.value === 'visible')
const queryKey = ['operations', 'pending-notice']
watch(enabled, visible => {
  if (!visible) return queryClient.cancelQueries({ queryKey })
})
const { data: pending } = useQuery({
  queryKey, enabled,
  queryFn: ({ signal }) => operations.pendingNotice(signal),
  refetchInterval: 60_000,
}, queryClient)
</script>

<template>
  <span class="sr-only" aria-live="polite">{{ pending ? '有待处理的系统异常' : '' }}</span>
  <NButton v-if="pending" quaternary type="warning" aria-label="待处理异常" title="待处理异常"
    @click="router.push({ name: 'operations-incidents', query: { status: 'open' } })">
    <template #icon><AppIcon name="bell" :size="20" tone="current" /></template>
    <span class="lt-sm:hidden">待处理异常</span>
  </NButton>
</template>
