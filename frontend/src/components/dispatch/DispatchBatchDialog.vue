<script setup lang="ts">
import { computed } from 'vue'
import { NProgress } from 'naive-ui'
import AppReportTable from '../AppReportTable.vue'
import type { CuttingMachine } from '../../types/cutting'
import type { PushBatchItem } from '../../utils/cuttingDispatchBatch'
import type { PushBatchState } from '../../composables/useCuttingDispatchBatch'
import { batchItemError, batchStatusLabel, isStaleFileError } from '../../utils/cuttingDispatchBatch'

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
const invalidBatchCount = computed(() => props.pushBatch.items.filter(batchItemError).length)
const batchStatusCounts = computed(() => {
  const counts: Record<string, number> = { sent: 0, duplicate: 0, failed: 0, pending: 0 }
  props.pushBatch.items.forEach(item => { counts[Object.hasOwn(counts, item.status) ? item.status : 'pending'] += 1 })
  return counts
})

const showResults = computed(() => props.pushBatch.saving || props.pushBatch.resultsReady)
const batchTableColumns = computed(() => [
  { key: 'c0', title: '文件名', align: 'left', fixed: 'left' },
  { key: 'c9', title: '识别材质', align: 'left' },
  { key: 'c10', title: '识别板厚（mm）', align: 'right' },
  { key: 'c1', title: '分段名', align: 'left', ellipsis: false },
  { key: 'c2', title: '材质', align: 'left', ellipsis: false },
  { key: 'c3', title: '板厚（mm）', align: 'right', ellipsis: false },
  { key: 'c4', title: '数量', align: 'right', ellipsis: false },
  ...(invalidBatchCount.value ? [{ key: 'c11', title: '参数有误' }] : []),
  ...(showResults.value ? [
    { key: 'c5', title: '派发状态', align: 'center' },
    { key: 'c12', title: '任务编号' },
    { key: 'c13', title: '处理说明' },
  ] as const : []),
  { key: 'c6', title: '操作', align: 'center', fixed: 'right', ellipsis: false },
] as const)
</script>

<template>
  <NModal :show="pushBatch.visible" :mask-closable="false" :close-on-esc="!pushBatch.saving" @update:show="visible => { if (!visible) emit('close') }">
      <div class="push-batch-dialog" role="dialog" aria-modal="true" aria-labelledby="push-batch-title" :aria-busy="pushBatch.saving" tabindex="-1">
        <header class="push-batch-header">
          <div class="push-batch-heading">
            <h2 id="push-batch-title">{{ pushBatch.resultsReady ? '派发结果' : pushBatch.saving ? '正在派发' : pushBatch.items.length === 1 ? '文件派发确认' : '批量派发确认' }}</h2>
            <span>共 {{ pushBatch.items.length }} 个文件</span>
          </div>
          <NButton attr-type="button" :disabled="pushBatch.saving" aria-label="关闭批量推送窗口" @click="emit('close')">×</NButton>
        </header>

        <div class="push-batch-content">
          <p v-if="scopeLabel" class="push-batch-scope"><span>文件范围</span>{{ scopeLabel }}</p>
          <div class="push-batch-common">
            <label><span>目标机床</span><AppSelect v-model="machineIp" :disabled="pushBatch.saving || pushBatch.resultsReady"><option value="" disabled>请选择目标机床</option><option v-for="machine in machines" :key="machine.machine_ip" :value="machine.machine_ip">{{ machineName(machine.machine_ip) }} · {{ machine.machine_ip }}（{{ machine.online ? '在线' : '未从列表确认在线' }}）</option></AppSelect></label>
            <label v-if="pushBatch.items.length > 1 && !showResults"><span>统一加工数量</span><div><NInputNumber v-model:value="bulkQuantity" aria-label="统一加工数量" name="bulk_quantity" :min="1" :max="10000" :step="1" autocomplete="off" :disabled="pushBatch.saving || pushBatch.resultsReady" :input-props="{ 'name': 'bulk_quantity', 'autocomplete': 'off' }" :precision="0" /><NButton attr-type="button" :disabled="pushBatch.saving || pushBatch.resultsReady" @click="emit('applyQuantity')">应用到全部</NButton></div></label>
          </div>

          <div class="push-batch-summary">
            <strong>文件明细</strong>
            <span v-if="pushBatch.resultsReady">已推送 {{ batchStatusCounts.sent }} · 失败 {{ batchStatusCounts.failed }} · 重复 {{ batchStatusCounts.duplicate }}</span>
            <span v-else-if="invalidBatchCount" class="push-batch-review" role="alert">{{ invalidBatchCount }} 项参数有误</span>
            <span v-else-if="!pushBatch.saving">加工参数可留空，数量默认 1 件</span>
          </div>
          <div v-if="pushBatch.error" class="push-batch-error" role="alert">{{ pushBatch.error }}</div>
          <div v-if="pushBatch.saving" class="push-batch-progress" role="status"><div><strong>{{ pushBatch.currentFilename }}</strong><span>{{ pushBatch.completed }} / {{ pushBatch.total }}</span></div><NProgress type="line" :percentage="pushBatch.total ? Math.round(pushBatch.completed / pushBatch.total * 100) : 0" :show-indicator="false" /><small>正在按顺序处理，请不要关闭页面。</small></div>

          <div class="push-batch-table-wrap">
            <AppReportTable class="push-batch-table" :columns="batchTableColumns" :items="pushBatch.items" :row-key="item => item.referenceKey" :paginate="false" :max-height="360" :row-class-name="item => !pushBatch.resultsReady && batchItemError(item) ? 'invalid' : ''" :loading="pushBatch.saving">
        <template #c0="{ row: item }"><strong class="push-batch-file" :title="item.filename">{{ item.filename }}</strong></template>
        <template #c9="{ row: item }">{{ item.parsed?.material || '--' }}</template>
        <template #c10="{ row: item }">{{ item.parsed ? item.parsed.thickness.toFixed(1) : '--' }}</template>
        <template #c11="{ row: item }"><span class="push-batch-review">{{ batchItemError(item) || '--' }}</span></template>
        <template #c12="{ row: item }">{{ item.dispatchId || '--' }}</template>
        <template #c13="{ row: item }">{{ item.error || '--' }}</template>
        <template #c1="{ row: item }"><span v-if="showResults || item.parsed?.intermediateProduct">{{ item.segmentName || '--' }}</span><NInput v-else v-model:value.trim="item.segmentName" :name="`segment_${item.referenceKey}`" :aria-label="`${item.filename} 分段名`" autocomplete="off" :disabled="pushBatch.saving || pushBatch.resultsReady" :maxlength="80" placeholder="例如 806C" :input-props="{ 'name': `segment_${item.referenceKey}`, 'aria-label': `${item.filename} 分段名`, 'autocomplete': 'off' }" /></template>
        <template #c2="{ row: item }"><span v-if="showResults">{{ item.material || '--' }}</span><NInput v-else v-model:value.trim="item.material" :name="`material_${item.referenceKey}`" :aria-label="`${item.filename} 材质`" autocomplete="off" :disabled="pushBatch.saving || pushBatch.resultsReady" :maxlength="80" placeholder="例如 A0" :input-props="{ 'name': `material_${item.referenceKey}`, 'aria-label': `${item.filename} 材质`, 'autocomplete': 'off' }" /></template>
        <template #c3="{ row: item }"><span v-if="showResults">{{ item.thickness === '' ? '--' : item.thickness }}</span><NInputNumber v-else :value="item.thickness === '' ? null : Number(item.thickness)" @update:value="item.thickness = $event ?? ''" :name="`thickness_${item.referenceKey}`" :aria-label="`${item.filename} 板厚`" autocomplete="off" :disabled="pushBatch.saving || pushBatch.resultsReady" inputmode="decimal" :min="0.01" :max="1000" :step="0.01" placeholder="例如 12" :input-props="{ 'name': `thickness_${item.referenceKey}`, 'aria-label': `${item.filename} 板厚`, 'autocomplete': 'off', 'inputmode': 'decimal' }" /></template>
        <template #c4="{ row: item }"><span v-if="showResults">{{ item.quantity ?? 1 }}</span><NInputNumber v-else v-model:value="item.quantity" :name="`quantity_${item.referenceKey}`" :aria-label="`${item.filename} 数量`" autocomplete="off" :disabled="pushBatch.saving || pushBatch.resultsReady" inputmode="numeric" :min="1" :max="10000" :step="1" :input-props="{ 'name': `quantity_${item.referenceKey}`, 'aria-label': `${item.filename} 数量`, 'autocomplete': 'off', 'inputmode': 'numeric' }" :precision="0" /></template>
        <template #c5="{ row: item }"><div class="push-batch-result"><span :class="item.status">{{ batchStatusLabel(item) }}</span></div></template>
        <template #c6="{ row: item }"><div class="push-batch-actions"><template v-if="pushBatch.resultsReady"><NButton v-if="item.status === 'failed' && isStaleFileError(item)" attr-type="button" :disabled="pushBatch.saving" @click="emit('refreshCatalog')">刷新清单重选</NButton><NButton v-else-if="item.status === 'failed' && (!item.dispatchId || item.retryable)" attr-type="button" :disabled="pushBatch.saving" @click="emit('retry', item)">{{ item.dispatchId ? '重试当前任务' : '重试创建并派发' }}</NButton><NButton v-if="item.status === 'duplicate' && item.dispatchId && (!item.statusChecked || item.retryable)" attr-type="button" :disabled="pushBatch.saving" @click="emit('retry', item)">核对并继续已有任务</NButton><NButton v-if="item.dispatchId && (item.status === 'failed' || item.status === 'duplicate')" attr-type="button" :disabled="pushBatch.saving" @click="emit('check', item)">核对状态</NButton><span v-if="item.status === 'sent'">已完成</span></template><NButton v-else class="push-batch-remove" attr-type="button" :disabled="pushBatch.saving" @click="emit('remove', item)">移除</NButton></div></template>
      </AppReportTable>
          </div>
        </div>

        <footer class="push-batch-footer">
          <template v-if="pushBatch.resultsReady"><span>可重试安全失败项；上传结果待核对的任务须先检查魔盒，系统不会自动重复上传。</span><NButton class="primary" attr-type="button" :disabled="pushBatch.saving" @click="emit('close')" type="primary">完成</NButton></template>
          <template v-else><div><NButton attr-type="button" :disabled="pushBatch.saving" @click="emit('close')">取消</NButton><NButton class="primary" attr-type="button" :disabled="pushBatch.saving || invalidBatchCount > 0 || !machineIp || !canPush" @click="emit('submit')" type="primary">{{ pushBatch.saving ? '顺序派发中…' : pushBatch.items.length === 1 ? '确认派发' : '确认并顺序派发' }}</NButton></div></template>
        </footer>
      </div>
    </NModal>
</template>

<style scoped>
.push-batch-dialog { width:min(1180px,var(--overlay-width-roomy)); max-height:calc(100vh - 2 * var(--space-6)); display:flex; flex-direction:column; overflow:hidden; color:var(--text-color-1); background:rgb(var(--container-bg-color)); border:var(--border-width) solid var(--theme-border-color); border-radius:var(--radius-large); box-shadow:var(--theme-popover-shadow); }
.push-batch-header,.push-batch-heading,.push-batch-summary,.push-batch-scope { display:flex; align-items:center; gap:var(--space-3); }
.push-batch-header { justify-content:space-between; padding:var(--space-4) var(--space-6); border-bottom:var(--border-width) solid var(--theme-border-color); }
.push-batch-header h2 { margin:0; font-size:var(--font-title); }
.push-batch-heading span,.push-batch-scope span,.push-batch-summary span { color:var(--text-color-3); font-size:var(--font-body); }
.push-batch-header button { width:var(--control-height-sm); flex:0 0 var(--control-height-sm); padding:0; }
.push-batch-content { min-height:0; overflow:auto; padding:var(--inset-roomy) var(--space-6) var(--space-6); }
.push-batch-scope { margin:0 0 var(--inset-roomy); color:var(--text-color-2); overflow-wrap:anywhere; }
.push-batch-scope span { flex:none; }
.push-batch-common { display:flex; align-items:end; gap:var(--space-6); flex-wrap:wrap; margin-bottom:var(--space-6); }
.push-batch-common label:first-child { flex:1 1 360px; min-width:0; max-width:560px; }
.push-batch-common label > span { display:block; margin-bottom:var(--form-label-gap-wide); font-size:var(--font-emphasis); font-weight:600; }
.push-batch-common label > div { display:flex; gap:var(--space-2); }
.push-batch-common .n-input-number { width:140px; }
.push-batch-summary { margin-bottom:var(--gap-content); justify-content:space-between; }
.push-batch-summary strong { font-size:var(--font-batch-count); }
.push-batch-error { margin-bottom:var(--inset-compact); padding:var(--space-1) 0; color:rgb(var(--error-color)); font-size:var(--font-auxiliary); }
.push-batch-progress { margin-bottom:var(--inset-compact); padding:11px 13px; background:rgb(var(--info-color) / .1); }
.push-batch-progress > div { display:flex; align-items:center; justify-content:space-between; gap:var(--gap-form); }
.push-batch-progress strong { min-width:0; overflow:hidden; color:var(--text-color-1); text-overflow:ellipsis; white-space:nowrap; font-size:var(--font-auxiliary); }
.push-batch-progress span,.push-batch-progress small { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.push-batch-table-wrap { min-width:0; }
.push-batch-table :deep(.n-data-table-td) { padding:var(--gap-content) var(--space-3); }
.push-batch-table :deep(.n-input-number) { width:132px; }
.push-batch-table :deep(.app-report-table-cell > .n-input) { width:120px; }
.push-batch-file { font-weight:600; }
.push-batch-table .push-batch-review,.push-batch-summary .push-batch-review { color:rgb(var(--error-color)); }
.push-batch-result { white-space:nowrap; }
.push-batch-result > span { display:inline-flex; padding:var(--space-1) 7px; color:rgb(var(--warning-color)); border-radius:var(--radius-pill); background:rgb(var(--warning-color) / .1); white-space:nowrap; }
.push-batch-result > span.sent,.push-batch-result > span.saved { color:var(--text-color-1); background:rgb(var(--success-color) / .1); }
.push-batch-result > span.failed { color:rgb(var(--error-color)); background:rgb(var(--error-color) / .1); }
.push-batch-result > span.pushing { color:var(--text-color-1); background:rgb(var(--info-color) / .1); }
.push-batch-result > span.duplicate { color:rgb(var(--warning-color)); background:rgb(var(--warning-color) / .1); }
.push-batch-remove { min-height:var(--control-height-xs); padding:0 var(--space-2); color:var(--text-color-2); border:var(--border-width) solid var(--theme-border-color); background:rgb(var(--container-bg-color)); }
.push-batch-actions { display:flex; align-items:center; justify-content:center; gap:var(--gap-compact); flex-wrap:nowrap; white-space:nowrap; }
.push-batch-actions button { display:block; min-height:var(--control-height-xs); margin:3px 0; padding:0 var(--space-2); }
.push-batch-actions button:disabled { cursor:not-allowed; }
.push-batch-actions span { color:var(--text-color-1); font-size:var(--font-auxiliary); }
.push-batch-footer { display:flex; align-items:center; justify-content:space-between; gap:var(--space-5); padding:15px var(--space-6); border-top:var(--border-width) solid var(--theme-border-color); background:var(--theme-table-header-color); }
.push-batch-footer > span { color:var(--text-color-3); font-size:var(--font-auxiliary); line-height:1.5; }
.push-batch-footer > div { display:flex; flex:0 0 auto; gap:var(--space-2); margin-left:auto; }
.push-batch-footer button { min-height:var(--control-height-action); padding:0 var(--space-4); white-space:nowrap; }
.push-batch-footer button:disabled,.push-batch-common button:disabled { cursor:not-allowed; }
@media (max-width:1050px) {
  .push-batch-header,.push-batch-content,.push-batch-footer { padding-inline:var(--space-4); }
  .push-batch-table :deep(.n-data-table-td),.push-batch-table :deep(.n-data-table-th) { padding-inline:7px; }
  .push-batch-table :deep(.n-input-number) { width:116px; }
  .push-batch-table :deep(.app-report-table-cell > .n-input) { width:100px; }
}
@media (max-width:560px) {
  .push-batch-dialog { width:100%; max-height:100vh; min-height:100vh; }
  .push-batch-header,.push-batch-content,.push-batch-footer { padding-inline:15px; }
  .push-batch-common { gap:var(--space-4); }
  .push-batch-footer { align-items:stretch; flex-direction:column; }
  .push-batch-footer > div { display:grid; grid-template-columns:1fr 1fr; margin-left:0; }
  .push-batch-footer > div .primary { grid-column:1/-1; }
}
.push-batch-error,.push-batch-progress { border-radius:var(--radius-compact); }
.push-batch-table-wrap { border-radius:var(--card-radius); }
</style>
