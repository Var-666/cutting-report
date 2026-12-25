<script setup lang="ts">
import { Field, FieldLabel } from '@/components/ui/field'
import { X } from '@lucide/vue'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Progress } from '@/components/ui/progress'
import StatusBadge from '@/components/common/StatusBadge.vue'
import NumberField from '@/components/common/NumberField.vue'
import AppDialog from '@/components/common/AppDialog.vue'
import { computed, useTemplateRef } from 'vue'
import { columnWidths } from '@/utils/resolveTableWidths'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { CuttingMachine } from '../../types/cutting'
import type { PushBatchItem } from '../../utils/cuttingDispatchBatch'
import type { PushBatchState } from '../../composables/useCuttingDispatchBatch'
import { batchItemError, batchStatusLabel, countBatchStatuses } from '../../utils/cuttingDispatchBatch'

const props = defineProps<{
  pushBatch: PushBatchState
  machines: CuttingMachine[]
  machineName: (ip: string) => string
  canPush: boolean
  scopeLabel?: string
}>()
const machineIp = defineModel<string>('machineIp', { required: true })
const bulkQuantity = defineModel<number>('bulkQuantity', { required: true })
const emit = defineEmits<{
  close: []; submit: []; applyQuantity: []; refreshCatalog: []
  remove: [item: PushBatchItem]
  retry: [item: PushBatchItem]; check: [item: PushBatchItem]
}>()
const tableWrap = useTemplateRef<HTMLElement>('tableWrap')
const invalidItems = computed(() => props.pushBatch.items.filter(batchItemError))

function badNumber(event: Event) {
  return (event.target as HTMLInputElement).validity.badInput
}

function locateInvalidRow() {
  const row = tableWrap.value?.querySelector<HTMLElement>('tr.invalid')
  row?.scrollIntoView({ block: 'center' })
  row?.focus({ preventScroll: true })
}

function batchRowProps(item: PushBatchItem) {
  const error = !props.pushBatch.resultsReady && batchItemError(item)
  return error ? { class: 'invalid', tabindex: -1, title: error } : {}
}

const batchStatusCounts = computed(() => countBatchStatuses(props.pushBatch.items))

const showResults = computed(() => props.pushBatch.saving || props.pushBatch.resultsReady)
const batchTableColumns = computed(() => [
  { key: 'c0', title: '文件名', ...columnWidths.file, align: 'left', fixed: 'left' },
  { key: 'version', title: '版本', min: 72, max: 112, grow: 1, align: 'left', render: (item: PushBatchItem) => item.version },
  ...(showResults.value ? [
    { key: 'c5', title: '派发状态', min: 136, max: 136, grow: 0, align: 'center' },
    { key: 'c13', title: '处理说明', min: 200, max: 360, grow: 2, align: 'left' },
    { key: 'c12', className: 'code-column', title: '任务编号', ...columnWidths.serial, align: 'left' },
  ] as const : []),
  { key: 'c9', className: 'code-column', title: '识别材质', ...columnWidths.code, align: 'left' },
  { key: 'c10', title: '识别板厚（mm）', ...columnWidths.length, align: 'right' },
  { key: 'c1', className: 'code-column', title: '分段名', ...columnWidths.editor, align: 'left' },
  { key: 'c2', className: 'code-column', title: '材质', ...columnWidths.editor, align: 'left' },
  { key: 'c3', title: '板厚（mm）', ...columnWidths.editor, align: 'right' },
  { key: 'c4', title: '数量', ...columnWidths.editor, align: 'right' },
  { key: 'c6', title: '操作', min: showResults.value ? 272 : 80, max: showResults.value ? 272 : 80, grow: 0, align: 'center', fixed: 'right' },
] as const)
</script>

<template>
  <AppDialog label="批量派发" class="push-batch-modal" :model-value="pushBatch.visible" :dismiss-outside="false" :dismiss-escape="!pushBatch.saving" @update:model-value="visible => { if (!visible) emit('close') }">
      <div class="push-batch-dialog" aria-labelledby="push-batch-title" :aria-busy="pushBatch.saving" tabindex="-1">
        <header class="push-batch-header">
          <div class="push-batch-heading">
            <h2 id="push-batch-title">{{ pushBatch.resultsReady ? '派发结果' : pushBatch.saving ? '正在派发' : pushBatch.items.length === 1 ? '文件派发确认' : '批量派发确认' }}</h2>
            <span>共 {{ pushBatch.items.length }} 个文件</span>
          </div>
          <Button variant="ghost" size="icon-sm" type="button" :disabled="pushBatch.saving" aria-label="关闭批量推送窗口" @click="emit('close')"><X /></Button>
        </header>

        <div class="push-batch-content">
          <p v-if="scopeLabel" class="push-batch-scope"><span>文件范围</span>{{ scopeLabel }}</p>
          <div class="push-batch-common">
            <Field v-slot="{ controlId }">
              <FieldLabel :for="controlId">目标机床</FieldLabel>
              <AppSelect :id="controlId" class="system-code" v-model="machineIp" :disabled="pushBatch.saving || pushBatch.resultsReady"><option value="" disabled>请选择目标机床</option><option v-for="machine in machines" :key="machine.machine_ip" :value="machine.machine_ip">{{ machineName(machine.machine_ip) }} · {{ machine.machine_ip }}（{{ machine.online ? '在线' : '未从列表确认在线' }}）</option></AppSelect>
            </Field>
            <Field v-if="pushBatch.items.length > 1 && !showResults" v-slot="{ controlId }">
              <FieldLabel :for="controlId">统一加工数量</FieldLabel>
              <div><NumberField :id="controlId" v-model="bulkQuantity" aria-label="统一加工数量" name="bulk_quantity" :min="1" :max="10000" :step="1" autocomplete="off" :disabled="pushBatch.saving || pushBatch.resultsReady" /><Button variant="outline" type="button" :disabled="pushBatch.saving || pushBatch.resultsReady" @click="emit('applyQuantity')">应用到全部</Button></div>
            </Field>
          </div>

          <div class="push-batch-summary">
            <strong>文件明细</strong>
            <span v-if="pushBatch.resultsReady">已推送 {{ batchStatusCounts.sent }} · 失败 {{ batchStatusCounts.failed }} · 重复 {{ batchStatusCounts.duplicate }}</span>
            <div v-else-if="invalidItems.length" class="push-batch-review">
              <span role="alert">{{ invalidItems.length }} 项参数有误，将跳过 · {{ invalidItems[0].filename }} · {{ batchItemError(invalidItems[0]) }}</span>
              <Button type="button" size="sm" variant="outline" @click="locateInvalidRow">定位首项</Button>
            </div>
            <span v-else-if="!pushBatch.saving">可逐行调整参数，数量留空按 1 件派发</span>
          </div>
          <div v-if="pushBatch.error" class="push-batch-error" role="alert">{{ pushBatch.error }}</div>
          <div v-if="pushBatch.saving" class="push-batch-progress" role="status"><div><strong>{{ pushBatch.currentFilename }}</strong><span>{{ pushBatch.completed }} / {{ pushBatch.total }}</span></div><Progress :model-value="pushBatch.total ? Math.round(pushBatch.completed / pushBatch.total * 100) : 0" /><small>正在按顺序处理，请不要关闭页面。</small></div>

          <div ref="tableWrap" class="push-batch-table-wrap">
            <AppReportTable table-id="dispatch-batch" aria-label="派发文件明细" class="push-batch-table" :columns="batchTableColumns" :items="pushBatch.items" :row-key="item => item.referenceKey" :paginate="false" :max-height="360" :row-props="batchRowProps" :loading="pushBatch.saving">
              <template #c0="{ row: item }"><span :title="item.filename">{{ item.filename }}</span></template>
              <template #c9="{ row: item }"><span :title="item.parsed?.material">{{ item.parsed?.material || '--' }}</span></template>
              <template #c10="{ row: item }">{{ item.parsed ? item.parsed.thickness.toFixed(1) : '--' }}</template>
              <template #c12="{ row: item }"><span :title="item.dispatchId">{{ item.dispatchId || '--' }}</span></template>
              <template #c13="{ row: item }"><span :title="item.error">{{ item.error || '--' }}</span></template>
              <template #c1="{ row: item }"><span v-if="pushBatch.resultsReady" :title="item.segmentName">{{ item.segmentName || '--' }}</span><Input v-else v-model.trim="item.segmentName" :name="`segment_${item.referenceKey}`" :aria-label="`${item.filename} 分段名`" autocomplete="off" :disabled="pushBatch.saving" :maxlength="80" placeholder="例如 806C" /></template>
              <template #c2="{ row: item }"><span v-if="pushBatch.resultsReady" :title="item.material">{{ item.material || '--' }}</span><Input v-else v-model.trim="item.material" :name="`material_${item.referenceKey}`" :aria-label="`${item.filename} 材质`" autocomplete="off" :disabled="pushBatch.saving" :maxlength="80" placeholder="例如 A0" /></template>
              <template #c3="{ row: item }"><span v-if="pushBatch.resultsReady">{{ item.thickness === '' ? '--' : item.thickness }}</span><NumberField v-else @input.capture="item.invalidThickness = badNumber($event)" :model-value="item.thickness === '' ? null : Number(item.thickness)" @update:model-value="item.thickness = $event ?? ''" :name="`thickness_${item.referenceKey}`" :aria-label="`${item.filename} 板厚`" autocomplete="off" :disabled="pushBatch.saving" inputmode="decimal" :min="0.01" :max="1000" :step="0.01" placeholder="例如 12" /></template>
              <template #c4="{ row: item }"><span v-if="pushBatch.resultsReady">{{ item.quantity ?? 1 }}</span><NumberField v-else v-model="item.quantity" @input.capture="item.invalidQuantity = badNumber($event)" :name="`quantity_${item.referenceKey}`" :aria-label="`${item.filename} 数量`" autocomplete="off" :disabled="pushBatch.saving" inputmode="numeric" :min="1" :max="10000" :step="1" /></template>
              <template #c5="{ row: item }">
                <StatusBadge
                  class="push-batch-result" :class="item.status"
                  :severity="item.status === 'sent' ? 'success' : item.status === 'failed' ? 'error' : item.status === 'pushing' ? 'info' : 'warning'"
                >{{ batchStatusLabel(item) }}</StatusBadge>
              </template>
              <template #c6="{ row: item }">
                <div class="push-batch-actions">
                  <template v-if="pushBatch.resultsReady">
                    <Button variant="outline" v-if="item.status === 'failed' && !batchItemError(item) && (!item.dispatchId || item.retryable)" type="button" :disabled="pushBatch.saving" @click="emit('retry', item)">{{ item.dispatchId ? '重试当前任务' : '重试创建并派发' }}</Button>
                    <Button variant="outline" v-if="item.status === 'duplicate' && item.dispatchId && item.retryable" type="button" :disabled="pushBatch.saving" @click="emit('retry', item)">按原参数继续</Button>
                    <Button variant="ghost" v-if="item.dispatchId && (item.status === 'failed' || item.status === 'duplicate')" type="button" :disabled="pushBatch.saving" @click="emit('check', item)">核对状态</Button>
                    <span v-if="item.status === 'sent'">—</span>
                  </template>
                  <Button variant="ghost" size="sm" v-else class="push-batch-remove" type="button" :aria-label="`移除 ${item.filename}`" :disabled="pushBatch.saving" @click="emit('remove', item)">移除</Button>
                </div>
              </template>
            </AppReportTable>
          </div>
        </div>

        <footer class="push-batch-footer">
          <template v-if="pushBatch.resultsReady">
            <span>上传结果不明确时，请先核对魔盒状态，避免重复上传。</span>
            <Button v-if="batchStatusCounts.failed" variant="outline" type="button" :disabled="pushBatch.saving" @click="emit('refreshCatalog')">刷新清单重选</Button>
            <Button type="button" :disabled="pushBatch.saving" @click="emit('close')">完成</Button>
          </template>
          <template v-else>
            <span class="push-target" role="status">
              <template v-if="machineIp">派发至 <strong>{{ machineName(machineIp) }}</strong> · <span class="system-code">{{ machineIp }}</span></template>
              <template v-else>请先选择目标机床</template>
            </span>
            <div>
              <Button variant="outline" type="button" :disabled="pushBatch.saving" @click="emit('close')">取消</Button>
              <Button type="button" :disabled="pushBatch.saving || invalidItems.length === pushBatch.items.length || !machineIp || !canPush" @click="emit('submit')">
                {{ pushBatch.saving ? '顺序派发中…' : `确认派发 ${pushBatch.items.length - invalidItems.length} 个文件` }}
              </Button>
            </div>
          </template>
        </footer>
      </div>
    </AppDialog>
</template>

<style scoped>
.push-batch-dialog { width:100%; max-height:calc(100vh - 2 * var(--space-6)); display:flex; flex-direction:column; overflow:hidden; color:var(--text-color-1); background:rgb(var(--container-bg-color)); border:var(--border-width) solid var(--theme-border-color); border-radius:var(--radius-large); box-shadow:var(--theme-popover-shadow); }
.push-batch-header,.push-batch-heading,.push-batch-summary,.push-batch-scope { display:flex; align-items:center; gap:var(--space-3); }
.push-batch-header { justify-content:space-between; padding:var(--space-3) var(--space-6); border-bottom:var(--border-width) solid var(--theme-border-color); }
.push-batch-header h2 { margin:0; font-size:var(--font-section-title); font-weight:600; }
.push-batch-heading span,.push-batch-scope span,.push-batch-summary span { color:var(--text-color-3); font-size:var(--font-body); }
.push-batch-content { min-height:0; flex:1 1 auto; overflow:auto; padding:var(--space-4) var(--space-6); }
.push-batch-scope { margin:0 0 var(--space-4); color:var(--text-color-2); overflow-wrap:anywhere; }
.push-batch-scope span { flex:none; }
.push-batch-common { display:flex; align-items:end; gap:var(--space-6); flex-wrap:wrap; margin-bottom:var(--space-4); }
.push-batch-common [data-slot="field"]:first-child { flex:1 1 360px; min-width:0; max-width:560px; }
.push-batch-common [data-slot="field-label"] { font-size:var(--font-auxiliary); font-weight:500; line-height:18px; color:var(--muted-foreground); }
.push-batch-common [data-slot="field"] > div { display:flex; gap:var(--space-2); }
.push-batch-common .number-field { width:140px; }
.push-batch-summary { min-height:var(--control-height-compact); margin-bottom:var(--space-2); justify-content:space-between; }
.push-batch-summary strong { flex:none; font-size:var(--font-batch-count); }
.push-batch-error { margin-bottom:var(--inset-compact); padding:var(--space-1) 0; color:rgb(var(--error-color)); font-size:var(--font-auxiliary); }
.push-batch-progress { margin-bottom:var(--inset-compact); padding:var(--space-3); background:rgb(var(--info-color) / .1); }
.push-batch-progress > div { display:flex; align-items:center; justify-content:space-between; gap:var(--gap-form); }
.push-batch-progress strong { min-width:0; overflow:hidden; color:var(--text-color-1); text-overflow:ellipsis; white-space:nowrap; font-size:var(--font-auxiliary); }
.push-batch-progress span,.push-batch-progress small { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.push-batch-table-wrap { min-width:0; overflow:hidden; }
.push-batch-table { --table-cell-padding:var(--space-2); }
.push-batch-table :deep(td .app-report-table-cell:has(input)) { width:96px; overflow:visible; }
.push-batch-table :deep(input) { height:var(--control-height-sm); padding-inline:var(--space-2); background:var(--card); }
.push-batch-table :deep(.number-field input) { text-align:right; font-variant-numeric:tabular-nums; }
.push-batch-table :deep(tr.invalid) { scroll-margin-block:var(--table-row-height); }
.push-batch-review { display:flex; align-items:center; gap:var(--space-2); min-width:0; }
.push-batch-review [role="alert"] { color:var(--destructive); overflow-wrap:anywhere; }
.push-batch-remove { color:var(--muted-foreground); }
.push-batch-actions { display:flex; align-items:center; justify-content:center; gap:var(--space-2); }
.push-batch-actions button { padding-inline:var(--space-2); }
.push-batch-actions span { color:var(--muted-foreground); }
.push-batch-footer { display:flex; align-items:center; justify-content:space-between; gap:var(--space-5); padding:var(--space-3) var(--space-6); border-top:var(--border-width) solid var(--theme-border-color); background:var(--theme-table-header-color); }
.push-batch-footer > span { color:var(--text-color-3); font-size:var(--font-auxiliary); line-height:1.5; }
.push-target { min-width:0; overflow-wrap:anywhere; }
.push-target strong { color:var(--text-color-1); font-size:var(--font-body); }
.push-batch-footer > div { display:flex; flex:0 0 auto; gap:var(--space-2); margin-left:auto; }
.push-batch-footer button { min-height:var(--control-height-action); padding:0 var(--space-4); white-space:nowrap; }
.push-batch-footer button:disabled,.push-batch-common button:disabled { cursor:not-allowed; }
@media (max-width:1050px) {
  .push-batch-header,.push-batch-content,.push-batch-footer { padding-inline:var(--space-4); }
}
@media (max-width:560px) {
  .push-batch-dialog { max-height:calc(100dvh - 2rem); }
  .push-batch-header,.push-batch-content,.push-batch-footer { padding-inline:15px; }
  .push-batch-common { gap:var(--space-4); }
  .push-batch-footer { align-items:stretch; flex-direction:column; }
  .push-batch-footer > div { display:grid; grid-template-columns:1fr 1fr; margin-left:0; }
  .push-batch-footer > div .primary { grid-column:1/-1; }
}
.push-batch-error,.push-batch-progress { border-radius:var(--radius-compact); }
.push-batch-table-wrap { border-radius:var(--card-radius); }
:global(.push-batch-modal) { width:min(1180px,var(--overlay-width-roomy)); overflow:hidden; }
</style>
