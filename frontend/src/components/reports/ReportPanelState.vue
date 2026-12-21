<script setup lang="ts">
import { Spinner } from '@/components/ui/spinner'
import { Button } from '@/components/ui/button'
import { Empty, EmptyDescription, EmptyMedia, EmptyTitle } from '@/components/ui/empty'
import { Inbox } from '@lucide/vue'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import type { PropType } from 'vue'


defineProps({
  type: { type: String as PropType<'loading' | 'empty' | 'error'>, default: 'empty', validator: (value: unknown) => ['loading', 'empty', 'error'].includes(String(value)) },
  title: { type: String, required: true },
  message: { type: String, default: '' },
  actionLabel: { type: String, default: '' },
})

defineEmits<{ action: [] }>()

</script>

<template>
  <Empty v-if="type === 'empty'" class="report-panel-state report-panel-state--empty flex-row rounded-none" role="status">
    <EmptyMedia class="mb-0"><Inbox class="size-5" aria-hidden="true" /></EmptyMedia>
    <div>
      <EmptyTitle class="text-sm">{{ title }}</EmptyTitle>
      <EmptyDescription v-if="message">{{ message }}</EmptyDescription>
    </div>
    <Button v-if="actionLabel" size="sm" variant="outline" @click="$emit('action')">{{ actionLabel }}</Button>
  </Empty>
  <div v-else class="report-panel-state" :class="`report-panel-state--${type}`" :role="type === 'error' ? undefined : 'status'">
    <Spinner v-if="type === 'loading'" />
    <FeedbackAlert v-if="type === 'error'" severity="error" :title="title">{{ message }}</FeedbackAlert>
    <div v-else><strong>{{ title }}</strong><p v-if="message">{{ message }}</p></div>
    <Button size="sm" variant="outline" v-if="actionLabel" @click="$emit('action')">{{ actionLabel }}</Button>
  </div>
</template>

<style scoped>
.report-panel-state{min-width:0;display:flex;align-items:center;justify-content:center;gap:var(--space-3);padding:var(--space-6) var(--space-4);color:var(--text-color-3);text-align:left;background:rgb(var(--container-bg-color))}
.report-panel-state>div{min-width:0;max-width:430px;overflow-wrap:anywhere}.report-panel-state strong{display:block;color:var(--text-color-1);font-size:var(--font-body)}.report-panel-state p{margin:var(--space-1) 0 0;color:var(--muted-foreground);font-size:var(--font-auxiliary);line-height:1.6}
.report-panel-state :deep([data-slot="alert"]){flex:1}.report-panel-state>[data-slot="button"]{flex-shrink:0}
@media(max-width:560px){.report-panel-state{align-items:flex-start;flex-direction:column;padding:var(--space-4)}.report-panel-state>[data-slot="button"]{width:100%}}
</style>
