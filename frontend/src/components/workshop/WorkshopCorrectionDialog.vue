<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { Spinner } from '@/components/ui/spinner'
import { X } from '@lucide/vue'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'
import { Item, ItemContent, ItemDescription, ItemTitle } from '@/components/ui/item'
import { Button } from '@/components/ui/button'
import { ToggleGroup, ToggleGroupItem } from '@/components/ui/toggle-group'
import { Textarea } from '@/components/ui/textarea'
import AppDialog from '@/components/common/AppDialog.vue'
import { computed } from 'vue'
import { formatChineseDateTime as time } from '../../utils/dateDisplay'
import type { User } from '../../types/auth'
import type { WorkshopCorrectionState } from '../../composables/useWorkshopCorrection'

const props = defineProps<{ correction: WorkshopCorrectionState; isWorker: boolean; availableWorkers: User[]; visibleCorrectionReasonPresets: string[] }>()
const correctionDialogOpen = computed(() => props.correction.visible)
const action = defineModel<'revoke' | 'reassign'>('action', { required: true })
const workerId = defineModel<string>('workerId', { required: true })
const reason = defineModel<string>('reason', { required: true })
const emit = defineEmits<{ close: []; submit: []; reason: [reason: string] }>()

function display(value: string | null | undefined) { return value || '--' }
</script>

<template>
  <AppDialog label="更正确认" :model-value="correctionDialogOpen" :dismiss-outside="false" :dismiss-escape="!correction.saving" @update:model-value="visible => { if (!visible) emit('close') }">
      <div class="confirmation-dialog" aria-labelledby="confirmation-dialog-title" tabindex="-1">
        <header><div><small>{{ isWorker ? '本人撤销' : '管理员更正' }}</small><h2 id="confirmation-dialog-title">{{ isWorker ? '撤销任务确认' : '更正确认人' }}</h2></div><Button variant="ghost" size="icon-sm" type="button" aria-label="关闭" :disabled="correction.saving" @click="emit('close')"><X /></Button></header>
        <div class="confirmation-dialog-task"><strong>{{ display(correction.row?.program_no) }}</strong><span>当前确认人：{{ correction.row?.confirmed_by }} · {{ time(correction.row?.confirmed_at) }}</span></div>
        <div v-if="correction.loading" class="confirmation-dialog-loading"><Spinner aria-hidden="true" />正在读取工人和审计记录…</div>
        <template v-else>
          <Field v-if="!isWorker" class="confirmation-dialog-field w-auto" v-slot="{ controlId }">
            <span :id="controlId" class="text-xs font-medium text-muted-foreground">更正方式</span>
            <RadioGroup v-model="action" :aria-labelledby="controlId" :disabled="correction.saving" class="mt-1 flex flex-wrap gap-x-5 gap-y-1">
              <FieldLabel class="min-h-8 cursor-pointer text-sm text-foreground">
                <RadioGroupItem value="revoke" />撤销为待确认
              </FieldLabel>
              <FieldLabel class="min-h-8 cursor-pointer text-sm text-foreground">
                <RadioGroupItem value="reassign" />直接改派给其他工人
              </FieldLabel>
            </RadioGroup>
          </Field>
          <Field v-if="!isWorker && action === 'reassign'" class="confirmation-dialog-field w-auto" v-slot="{ controlId }">
            <FieldLabel :for="controlId">目标工人</FieldLabel>
            <AppSelect :id="controlId" v-model="workerId" :disabled="correction.saving" required><option value="" disabled>请选择工人</option><option v-for="worker in availableWorkers" :key="worker.user_id" :value="worker.user_id">{{ worker.display_name }}{{ worker.company_no || worker.username ? ` · ${worker.company_no || worker.username}` : '' }}</option></AppSelect><small v-if="!availableWorkers.length">只显示已登录过系统的可用工人账号。</small>
          </Field>
          <div class="confirmation-reason-presets">
            <span>常用原因</span>
            <ToggleGroup type="single" :model-value="reason" variant="outline" size="sm" :spacing="2"
              class="max-w-full flex-wrap" aria-label="常用更正原因" :disabled="correction.saving">
              <ToggleGroupItem v-for="preset in visibleCorrectionReasonPresets" :key="preset" :value="preset"
                class="h-auto max-w-full py-1.5 whitespace-normal" @click="emit('reason', preset)">{{ preset }}</ToggleGroupItem>
            </ToggleGroup>
          </div>
          <Field class="confirmation-dialog-field w-auto" v-slot="{ controlId }">
            <FieldLabel :for="controlId">更正原因</FieldLabel>
            <Textarea :id="controlId" v-model="reason" :disabled="correction.saving" name="correction_reason" autocomplete="off" :maxlength="200" placeholder="选择常用原因，或直接填写其他原因…" required />
          </Field>
          <p v-if="correction.error" class="confirmation-dialog-error" role="alert">{{ correction.error }}</p>
          <section v-if="!isWorker" class="confirmation-audit-list">
            <h3>该任务的确认记录</h3>
            <p v-if="!correction.audits.length">暂无历史更正记录</p>
            <Item v-for="audit in correction.audits" :key="audit.audit_id" as="article" size="sm"
              class="rounded-none border-0 border-b border-border px-0 py-2">
              <ItemContent class="min-w-0 [overflow-wrap:anywhere]">
                <ItemTitle class="grid w-full grid-cols-1 gap-y-1 text-[length:var(--font-auxiliary)] min-[561px]:grid-cols-[90px_minmax(0,1fr)]">
                  <strong>{{ audit.action_label }}</strong>
                  <span>{{ audit.previous_worker_name || '待确认' }} → {{ audit.new_worker_name || '待确认' }}</span>
                </ItemTitle>
                <ItemDescription class="line-clamp-none text-[length:var(--font-auxiliary)] text-pretty">
                  {{ audit.operated_by_name }} · {{ time(audit.operated_at) }} · {{ audit.reason }}
                </ItemDescription>
              </ItemContent>
            </Item>
          </section>
        </template>
        <footer><Button variant="outline" type="button" :disabled="correction.saving" @click="emit('close')">取消</Button><Button :variant="action === 'revoke' ? 'destructive' : 'default'" type="button" :disabled="correction.loading || correction.saving || (!isWorker && action === 'reassign' && !workerId)" @click="emit('submit')" :loading="correction.saving">{{ correction.saving ? '保存中…' : isWorker ? '撤销任务确认' : action === 'reassign' ? '改派确认人' : '撤销任务确认' }}</Button></footer>
      </div>
    </AppDialog>
</template>
