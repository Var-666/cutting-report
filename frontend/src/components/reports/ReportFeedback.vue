<script setup lang="ts">
import { Button } from '@/components/ui/button'
import FeedbackAlert from '@/components/common/FeedbackAlert.vue'
import type { PropType } from 'vue'

defineProps({
  type: { type: String as PropType<'info' | 'warning' | 'error' | 'success'>, default: 'info', validator: (value: unknown) => ['info', 'warning', 'error', 'success'].includes(String(value)) },
  title: { type: String, required: true },
  message: { type: String, default: '' },
  actionLabel: { type: String, default: '' },
  dismissible: { type: Boolean, default: false },
})

defineEmits<{ action: []; dismiss: [] }>()

</script>

<template>
  <FeedbackAlert class="report-feedback" :class="`report-feedback--${type}`" :severity="type" :title="title" :role="type === 'error' ? 'alert' : 'status'" aria-live="polite">
    <template #default>
      <div class="report-feedback__content"><span>{{ message }}</span><div v-if="actionLabel || dismissible" class="report-feedback__actions">
        <Button size="sm" variant="outline" v-if="actionLabel" class="report-feedback__action" @click="$emit('action')">{{ actionLabel }}</Button>
        <Button size="sm" variant="ghost" v-if="dismissible" class="report-feedback__dismiss" aria-label="关闭提示" @click="$emit('dismiss')">关闭</Button>
      </div></div>
    </template>
  </FeedbackAlert>
</template>

<style scoped>
.report-feedback{margin:var(--space-4) 0;overflow-wrap:anywhere}.report-feedback__content{display:flex;align-items:center;flex-wrap:wrap;gap:var(--space-2) var(--space-3)}.report-feedback__content>span{min-width:0}.report-feedback__actions{display:flex;flex-wrap:wrap;gap:var(--space-2);min-width:0}
</style>
