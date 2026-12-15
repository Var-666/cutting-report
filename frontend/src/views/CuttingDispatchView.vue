<script setup lang="ts">
import { reportAsyncError } from '../api/browserObservations.ts'

import AppReportTable from '../components/AppReportTable.vue'
import DispatchBatchDialog from '../components/dispatch/DispatchBatchDialog.vue'
import DispatchHistoryTable from '../components/dispatch/DispatchHistoryTable.vue'
import DispatchHistoryTrend from '../components/dispatch/DispatchHistoryTrend.vue'
import { useCuttingFileBrowser, type FileBrowserScope } from '../composables/useCuttingFileBrowser'
import { useCuttingDispatchHistory } from '../composables/useCuttingDispatchHistory'
import { useCuttingDispatchBatch } from '../composables/useCuttingDispatchBatch'
import type { CuttingFile } from '../types/cutting'

import { toError } from '../utils/errors'
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { NAutoComplete, NTag } from 'naive-ui'
import CatalogTreeNode from '../components/CatalogTreeNode.vue'
import AppIcon from '../components/AppIcon.vue'
import { cuttingFileKey as fileKey } from '../utils/cuttingDispatchBatch.ts'
import { formatChineseDateTime as formatTime } from '../utils/dateDisplay.ts'
import { useUnsavedChanges } from '../composables/useUnsavedChanges.ts'
import { useCuttingDispatchStatus } from '../composables/useCuttingDispatchStatus'
import DispatchSourceHeader from '../components/dispatch/DispatchSourceHeader.vue'
import { mergeOwnedQuery, queryPositiveInteger, queryText, sameRouteQuery } from '../utils/reportRouteState.ts'

const pageActive = ref(true)
const route = useRoute()
const router = useRouter()
let lifecycleSequence = 0
let lifecycleController: AbortController | null = null
let firstActivation = true

function beginLifecycleRequest() {
  lifecycleController?.abort()
  lifecycleController = new AbortController()
  return { sequence: ++lifecycleSequence, signal: lifecycleController.signal }
}
const {
  dispatchForm, systemStatus, statusLoading, statusError, machines, machineName, loadRuntimeStatus, cancelStatusRead,
} = useCuttingDispatchStatus({ pageActive, activation: () => lifecycleSequence, showNotice })
const operatingId = ref('')
const notice = ref('')
const noticeType = ref('info')
const fileScopeKeys = ['project_id', 'catalog_id', 'keyword', 'file_format', 'page']
let writtenScopePath = ''
function readFileScope(): FileBrowserScope {
  const format = queryText(route.query.file_format)
  return {
    projectId: queryText(route.query.project_id),
    catalogId: queryText(route.query.catalog_id),
    keyword: queryText(route.query.keyword).trim().slice(0, 128),
    format: /^\.[^./\\\s]{1,127}$/.test(format) ? format.toLowerCase() : '',
    page: queryPositiveInteger(route.query.page),
  }
}
const {
  rows, selectedFiles, selectingAll, loading, page,
  requestedPage, pageSize, total, projectOptions, projectSearch,
  projectSuggestions, projects, catalogTree, fileKeyword,
  appliedFileKeyword, appliedFileFormat, fileFormats, fileError, selectedProject, selectedCatalog, projectExpanded,
  expandedCatalogIds, projectLoading, catalogLoading, allCatalogFilesSelected,
  someCatalogFilesSelected, selectedPath, clearSelectedFiles, setFileSelected, toggleCatalogFiles,
  expandCatalog, loadProjects, openSelectedProject, selectProject, toggleProject,
  selectCatalog, applyFileSearch, applyFileFormat, retryFileLoad, loadFiles, changePage, refreshVisibleFileStatuses,
  projectsLoaded, restoreScope, pauseDirectory,
} = useCuttingFileBrowser({
  pageActive,
  systemStatus,
  isDispatching: () => pushBatch.saving,
  initialScope: readFileScope(),
  rememberScope,
  notice,
  showNotice,
})
const {
  histories, historyPage, historyPageSize, historyTotal, historyLoading,
  historyError, loadHistory, changeHistoryPage, startHistoryPolling, pauseHistory,
  trend, trendLoading, trendError, trendFilters, selectedHistoryDay, historyDateType, historySelectionLabel,
  loadTrend, refreshHistory, applyHistoryFilters, selectHistoryDay, clearHistoryFilters,
} = useCuttingDispatchHistory({
  pageActive,
  isBusy: () => Boolean(operatingId.value || pushBatch.saving),
})
const {
  bulkQuantity, pushBatch, pushBatchDirty, openPushBatch, closePushBatch, removePushBatchItem, applyBulkQuantity,
  submitPushBatch, retryBatchItem, checkBatchItem, refreshBatchCatalog,
} = useCuttingDispatchBatch({
  selectedFiles,
  clearSelectedFiles,
  dispatchForm,
  systemStatus,
  operatingId,
  loadHistory: refreshHistory,
  refreshVisibleFileStatuses,
  loadFiles: () => loadFiles(1, appliedFileKeyword.value, appliedFileFormat.value, true),
  showNotice,
})

const dispatchBusy = computed(() => pushBatch.saving || Boolean(operatingId.value))
const canDiscardDispatch = useUnsavedChanges(
  pushBatchDirty,
  '离开将丢弃尚未提交的派发参数。',
  dispatchBusy,
)

onBeforeRouteUpdate(async (to, from) => {
  if (to.fullPath === writtenScopePath || fileScopeKeys.every(key => queryText(to.query[key]) === queryText(from.query[key]))) return
  const allowed = await canDiscardDispatch('切换文件查看范围将丢弃尚未提交的派发参数。')
  if (allowed) closePushBatch()
  return allowed
})

watch(() => route.fullPath, (path, previous) => {
  const internal = path === writtenScopePath
  writtenScopePath = ''
  if (internal || route.name !== 'cutting-dispatch' || !pageActive.value) return
  const prior = router.resolve(previous).query
  if (fileScopeKeys.some(key => queryText(route.query[key]) !== queryText(prior[key]))) {
    restoreScope(readFileScope()).catch(reportAsyncError)
  }
})

async function requestBatchClose() {
  if (!pushBatch.visible || !await canDiscardDispatch('关闭将丢弃尚未提交的批量派发参数。', pushBatchDirty.value)) return
  closePushBatch()
}

const selectedFileCount = computed(() => selectedFiles.value.size)
const fileSearchDirty = computed(() => fileKeyword.value.trim() !== appliedFileKeyword.value)
const fileSelectionBlocked = computed(() => loading.value || pushBatch.saving || fileSearchDirty.value || !systemStatus.value?.can_push)
const selectAllBlocked = computed(() => !total.value || fileSelectionBlocked.value)
const showFileFormat = computed(() => Boolean(selectedCatalog.value && (fileFormats.value.length > 1 || appliedFileFormat.value)))
const appliedFileScope = computed(() => [
  appliedFileKeyword.value ? `关键词「${appliedFileKeyword.value}」` : '全部文件',
  appliedFileFormat.value ? appliedFileFormat.value.toUpperCase() : '全部格式',
].join(' · '))
const dispatchScope = computed(() => selectedCatalog.value ? `${selectedPath.value} · ${appliedFileScope.value}` : '')
const historyMachineIps = computed(() => [...new Set([
  ...(trend.value?.machine_ips || []), ...machines.value.map(machine => machine.machine_ip),
  ...(systemStatus.value?.magic_box.machine_ips || []),
  ...(trendFilters.value.machine_ip ? [trendFilters.value.machine_ip] : []),
])].sort())

function showNotice(message: string, type = 'info') {
  notice.value = message
  noticeType.value = type
}

function rememberScope({ projectId, catalogId, keyword, format, page }: FileBrowserScope) {
  const query = mergeOwnedQuery(route.query, fileScopeKeys, {
    project_id: projectId, catalog_id: catalogId, keyword, file_format: format, page: page && page > 1 ? page : undefined,
  })
  if (sameRouteQuery(route.query, query)) return
  writtenScopePath = router.resolve({ query }).fullPath
  router.replace({ query }).catch(reportAsyncError)
}

function openSinglePush(file: CuttingFile) {
  if (pushBatch.visible || dispatchBusy.value || fileSelectionBlocked.value) return
  selectedFiles.value = new Map([[fileKey(file), file]])
  openPushBatch()
}

async function initializePage({ refreshProjects = true } = {}) {
  const { sequence, signal } = beginLifecycleRequest()
  try {
    await Promise.allSettled([
      loadRuntimeStatus({ signal }),
      ...(refreshProjects ? [loadProjects(readFileScope())] : []),
      refreshHistory({ signal }),
    ])
  } catch (caught) {
    const error = toError(caught)
    if (error.name !== 'AbortError' && sequence === lifecycleSequence) showNotice(error.message, 'error')
  } finally {
    if (sequence === lifecycleSequence) {
      lifecycleController = null
    }
  }
}

function pausePage() {
  if (!pageActive.value) return
  pageActive.value = false
  closePushBatch()
  lifecycleSequence += 1
  lifecycleController?.abort()
  lifecycleController = null
  cancelStatusRead()
  pauseDirectory()
  pauseHistory()
}

onMounted(() => {
  startHistoryPolling()
  initializePage().catch(reportAsyncError)
})

onActivated(async () => {
  pageActive.value = true
  startHistoryPolling()
  if (firstActivation) {
    firstActivation = false
    return
  }
  await initializePage({ refreshProjects: !projectsLoaded.value })
})
onDeactivated(pausePage)
onBeforeUnmount(pausePage)

const fileTableColumns = [
  { key: 'c0', title: '', width: 48, align: 'center', fixed: 'left', ellipsis: false },
  { key: 'c1', title: "文件名", minWidth: 220, align: 'left' },
  { key: 'c3', title: "中间产品", width: 112, align: 'left' },
  { key: 'c4', title: "文件格式", width: 80, align: 'left' },
  { key: 'c5', title: "版本", width: 72, align: 'left' },
  { key: 'c6', title: "操作人", width: 96, align: 'left' },
  { key: 'c7', title: "操作人工号", width: 112, align: 'left' },
  { key: 'c8', title: "操作时间", width: 184, align: 'left' },
  { key: 'c9', title: "派发状态", width: 184, align: 'center' },
  { key: 'c10', title: "操作", width: 148, align: 'center', fixed: 'right', ellipsis: false }
] as const

</script>

<template>
  <DispatchSourceHeader :status="systemStatus" :has-error="Boolean(statusError)" />

  <div v-if="statusError" class="dispatch-notice error" role="alert">
    <span>{{ statusError }}</span>
    <NButton attr-type="button" :disabled="statusLoading" @click="loadRuntimeStatus({ force: true })">重新检查</NButton>
  </div>
  <div v-if="notice" class="dispatch-notice" :class="{ error: noticeType === 'error' }" :role="noticeType === 'error' ? 'alert' : 'status'">
    <span>{{ notice }}</span>
    <NButton attr-type="button" @click="notice = ''">关闭</NButton>
  </div>

  <div class="dispatch-workspace download-workspace">
    <aside class="panel directory-panel">
      <div class="panel-title">
        <div><span class="dispatch-section-icon"><AppIcon name="briefcase" size="17" /></span><h2>项目目录</h2></div>
        <p>{{ projectOptions.length }} 个支持项目</p>
      </div>
      <div class="project-search">
        <label for="project-selector">支持项目</label>
        <!-- Suggestions omit label so selecting a project keeps the search text editable. -->
        <NAutoComplete v-model:value="projectSearch" class="project-selector" :input-props="{ id: 'project-selector', 'aria-label': '搜索并选择支持项目', name: 'cutting_project' }" :options="projectSuggestions" :get-show="() => true" :render-label="option => (option as { displayLabel: string }).displayLabel" :menu-props="{ class: 'dispatch-project-menu', style: { width: 'max-content', maxWidth: 'var(--overlay-width-compact)' } }" clearable show-empty :disabled="projectLoading || !projectOptions.length" :placeholder="projectLoading ? '正在读取项目…' : projectOptions.length ? '输入项目名称或船号…' : '暂无支持项目'" @select="openSelectedProject">
          <template #empty>没有匹配的支持项目</template>
        </NAutoComplete>
      </div>
      <div class="directory-scroll" :aria-busy="projectLoading || catalogLoading">
        <div v-if="projectLoading" class="directory-message">正在读取项目…</div>
        <ul v-else-if="projects.length" class="project-tree" role="tree" aria-label="PDM项目目录">
          <li v-for="project in projects" :key="project.project_id" class="project-node" role="treeitem" :aria-expanded="selectedProject?.project_id === project.project_id && projectExpanded">
            <div class="project-node-row" :class="{ selected: selectedProject?.project_id === project.project_id && !selectedCatalog }">
              <button class="project-toggle" type="button" :aria-label="`${selectedProject?.project_id === project.project_id && projectExpanded ? '收起' : '展开'}${project.project_name}`" @click="toggleProject(project)"><span :class="{ expanded: selectedProject?.project_id === project.project_id && projectExpanded }">›</span></button>
              <span class="dispatch-folder project-folder" aria-hidden="true"></span>
              <button class="project-label" type="button" :title="project.project_name" @click="selectProject(project)"><strong>{{ project.project_name }}</strong><small>{{ project.ship_no || '未标注船号' }}</small></button>
            </div>
            <ul v-if="selectedProject?.project_id === project.project_id && projectExpanded" class="project-catalogs" role="group">
              <li v-if="catalogLoading" class="directory-message">正在读取目录…</li>
              <template v-else><CatalogTreeNode v-for="node in catalogTree" :key="node.catalog_id" :node="node" :selected-id="String(selectedCatalog?.catalog_id || '')" :expanded-ids="expandedCatalogIds" @select="selectCatalog" @toggle="expandCatalog" /></template>
              <li v-if="!catalogLoading && !catalogTree.length" class="directory-message">该项目没有目录</li>
            </ul>
          </li>
        </ul>
        <div v-else class="directory-message">没有找到匹配的项目</div>
      </div>
    </aside>

    <section class="panel dispatch-files-panel">
      <div class="panel-title">
        <div><span class="dispatch-section-icon"><AppIcon name="file" size="17" /></span><h2>目录文件</h2></div>
        <p v-if="!selectedCatalog">请选择目录</p>
      </div>
      <div class="selected-directory"><span>当前位置</span><strong>{{ selectedPath }}</strong></div>
      <form class="file-name-search" @submit.prevent="applyFileSearch">
        <label for="file-keyword">当前目录内查找文件</label>
        <div :class="{ 'with-file-format': showFileFormat }">
          <NInput id="file-keyword" v-model:value.trim="fileKeyword" name="file_keyword" autocomplete="off" :disabled="!selectedCatalog" placeholder="输入文件名或中间产品…" :input-props="{ 'id': 'file-keyword', 'name': 'file_keyword', 'autocomplete': 'off' }" />
          <AppSelect v-if="showFileFormat" :model-value="appliedFileFormat" class="file-format-filter" aria-label="文件格式" :disabled="loading" @update:model-value="applyFileFormat">
            <option value="">全部格式</option>
            <option v-if="appliedFileFormat && !fileFormats.includes(appliedFileFormat)" :value="appliedFileFormat">{{ appliedFileFormat.toUpperCase() }}</option>
            <option v-for="format in fileFormats" :key="format" :value="format">{{ format.toUpperCase() }}</option>
          </AppSelect>
          <NButton attr-type="submit" :disabled="!selectedCatalog || loading">{{ loading ? '查询中…' : '查询' }}</NButton>
        </div>
      </form>
      <div v-if="fileError" class="dispatch-notice error" role="alert"><span>文件读取失败：{{ fileError }}{{ rows.length ? '；当前仍显示上次查询结果。' : '' }}</span><NButton :disabled="loading" @click="retryFileLoad">重试</NButton></div>
      <div class="download-batch-toolbar" aria-live="polite">
        <span>已选择 <strong>{{ selectedFileCount }}</strong> / 100 项
          <small v-if="selectedCatalog">当前范围 {{ appliedFileScope }}，全选覆盖该范围的所有分页</small>
          <small v-if="fileSearchDirty">关键词待应用，查询后可选择或派发</small>
        </span>
        <div><NButton attr-type="button" :disabled="!selectedFileCount || pushBatch.saving" @click="clearSelectedFiles">清空选择</NButton><NButton class="primary" attr-type="button" aria-label="批量设置参数并派发已选文件" :disabled="!selectedFileCount || fileSelectionBlocked" @click="openPushBatch" type="primary">设置参数并派发</NButton></div>
      </div>
      <div class="dispatch-table-wrap" :aria-busy="loading">
        <div v-if="loading" class="dispatch-loading" role="status">{{ selectingAll ? '正在选择所有分页的文件…' : `正在加载第 ${requestedPage} 页…` }}</div>
        <AppReportTable :flex-height="rows.length === 0" :max-height="null" :columns="fileTableColumns" :items="rows" :total="total" :page="page" :page-size="pageSize" @page="changePage" :row-key="row => fileKey(row)" aria-label="文件查询结果" :row-class-name="row => (selectedFiles.has(fileKey(row))) ? 'selected' : ''" :loading="loading">
        <template #header-c0><div class="download-check-cell"><NCheckbox :checked="allCatalogFilesSelected" :indeterminate="someCatalogFilesSelected" :disabled="selectAllBlocked" :aria-disabled="selectAllBlocked || undefined" aria-label="全选当前目录所有分页的可派发文件" @update:checked="toggleCatalogFiles($event)" /></div></template>
        <template #c0="{ row }"><div class="download-check-cell"><NCheckbox :checked="selectedFiles.has(fileKey(row))" :disabled="fileSelectionBlocked || !row.path_available" :aria-disabled="fileSelectionBlocked || !row.path_available || undefined" :aria-label="`选择文件 ${row.document_no}`" @update:checked="setFileSelected(row, $event)" /></div></template>
        <template #c1="{ row }"><div class="file-name-cell"><strong>{{ row.document_no }}</strong></div></template>
        <template #c3="{ row }">{{ row.pbs_info || '--' }}</template>
        <template #c4="{ row }"><div class="file-extension">{{ row.file_format?.toUpperCase() || '--' }}</div></template>
        <template #c5="{ row }">{{ row.version || row.physical_version_code?.trim() || row.physical_version_no || '--' }}</template>
        <template #c6="{ row }">{{ row.operator || row.physical_file_operator || '--' }}</template>
        <template #c7="{ row }">{{ row.operator_job_no || row.physical_file_operator_job_no || '--' }}</template>
        <template #c8="{ row }">{{ formatTime(row.operate_time || row.physical_file_date) }}</template>
        <template #c9="{ row }"><template v-if="row.dispatch_status"><NTag class="dispatch-status" :class="row.dispatch_status.status" size="small" :type="row.dispatch_status.status === 'failed' ? 'error' : 'info'">{{ row.dispatch_status.status_label }}</NTag><small class="dispatch-project-name">{{ row.dispatch_status.stage_label }}</small></template><span v-else class="dispatch-project-name">暂无记录</span></template>
        <template #c10="{ row }"><div class="file-download-cell"><NButton attr-type="button" :disabled="fileSelectionBlocked || !row.path_available" :aria-label="`派发 ${row.document_no}`" @click="openSinglePush(row)">设置并派发</NButton><small v-if="!row.path_available" :title="row.path_error || '路径不可用'">{{ row.path_error || '路径不可用' }}</small></div></template>
      <template #empty>{{ fileError ? '文件读取失败，请重试' : selectedCatalog ? (appliedFileKeyword || appliedFileFormat) ? '当前目录没有匹配的文件' : '当前目录没有文件' : '请从左侧选择一个目录' }}</template>
      </AppReportTable>
      </div>
      <p v-if="systemStatus && !systemStatus.can_push" class="dispatch-download-hint">当前文件来源或魔盒服务不可用，暂不可派发。</p>
    </section>

  </div>

  <section class="panel dispatch-history-panel" :aria-busy="historyLoading">
    <div class="panel-title"><div><span class="dispatch-section-icon green"><AppIcon name="check" size="17" /></span><h2>派发记录</h2></div></div>
    <DispatchHistoryTrend :trend="trend" :filters="trendFilters" :loading="trendLoading" :error="trendError" :selected-day="selectedHistoryDay" :selected-date-type="historyDateType" :machine-ips="historyMachineIps" :machine-name="machineName" :disabled="!!operatingId || pushBatch.saving" @apply="applyHistoryFilters" @select-day="selectHistoryDay" @clear="clearHistoryFilters" @retry="loadTrend()" />
    <p class="dispatch-history-scope">当前明细：{{ historySelectionLabel }}<template v-if="trendFilters.machine_ip"> · {{ machineName(trendFilters.machine_ip) }}（{{ trendFilters.machine_ip }}）</template></p>
    <div v-if="historyError" class="global-error" role="alert"><span>派发记录读取失败：{{ historyError }}</span><NButton attr-type="button" :disabled="historyLoading" @click="loadHistory()">重试</NButton></div>
    <div v-if="historyLoading && !histories.length" class="dispatch-empty-history" role="status"><span class="spinner dark" aria-hidden="true"></span><strong>正在读取派发记录</strong></div>
    <div v-else-if="histories.length" class="dispatch-table-wrap"><DispatchHistoryTable :histories="histories" :history-total="historyTotal" :history-page="historyPage" :history-page-size="historyPageSize" :project-options="projectOptions" :machine-name="machineName" :timezone="trend?.timezone" :loading="historyLoading || !!operatingId || pushBatch.saving" @page="changeHistoryPage" /></div>
    <div v-else-if="!historyError" class="dispatch-empty-history"><i><AppIcon name="send" size="20" /></i><strong>暂无派发记录</strong></div>

  </section>

  <div v-if="selectedFileCount && !pushBatch.visible" class="mobile-selection-bar-spacer" aria-hidden="true"></div>
  <aside v-if="selectedFileCount && !pushBatch.visible" class="mobile-selection-bar" aria-label="已选文件操作">
    <span><small>已选</small><strong>{{ selectedFileCount }}</strong><small>/ 100 项</small></span>
    <NButton attr-type="button" :disabled="pushBatch.saving" @click="clearSelectedFiles">清空</NButton>
    <NButton class="primary" attr-type="button" aria-label="批量设置参数并派发已选文件" :disabled="fileSelectionBlocked" @click="openPushBatch" type="primary"><AppIcon name="send" size="16" tone="light" />设置参数并派发</NButton>
  </aside>

    <DispatchBatchDialog
      :push-batch="pushBatch" v-model:machine-ip="dispatchForm.machineIp" v-model:bulk-quantity="bulkQuantity"
      :scope-label="dispatchScope"
      :machines="machines" :machine-name="machineName" :can-push="!!systemStatus?.can_push"
      @close="requestBatchClose" @submit="submitPushBatch" @apply-quantity="applyBulkQuantity"
      @remove="removePushBatchItem"
      @retry="retryBatchItem" @check="checkBatchItem" @refresh-catalog="refreshBatchCatalog"
    />
</template>

<style scoped>
.dispatch-project-name { color:var(--muted); font-size:var(--font-auxiliary); white-space:nowrap; }
.dispatch-notice { display:flex; align-items:center; gap:var(--space-3); margin-bottom:var(--panel-stack-gap); padding:var(--space-1) 0; color:var(--text-color-1); font-size:var(--font-auxiliary); margin:var(--gap-content) 0 0; }
.dispatch-notice.error { color:rgb(var(--error-color)); }
.dispatch-notice button { min-height:var(--control-height-xs); margin-left:auto; padding:0 var(--space-2); }
.dispatch-workspace { display:grid; grid-template-columns:minmax(0,1.8fr) minmax(300px,.72fr); gap:var(--space-6); align-items:start; margin:var(--space-6) 0 0; }
.dispatch-files-panel { min-width:0; }
.download-workspace .dispatch-files-panel { display:flex; min-height:600px; flex-direction:column; }
.download-workspace .dispatch-table-wrap { display:flex; flex:1 1 auto; min-height:260px; }
.directory-panel { min-width:0; }
.project-search,.file-name-search { border-bottom:var(--border-width) solid var(--theme-border-color); }
.project-search label,.file-name-search label { display:block; margin-bottom:var(--form-label-gap); color:var(--text-color-2); font-size:var(--font-auxiliary); font-weight:700; }
.project-search label small { margin-left:5px; color:var(--text-color-3); font-size:var(--font-auxiliary); font-weight:400; }
.project-search > div,.file-name-search > div { display:flex; gap:var(--gap-action); }
.project-search .project-selector,.file-name-search input { width:100%; min-width:0; }
.project-search .project-selector { height:var(--control-height-md); font-size:var(--font-control); }
.project-search :deep(.n-input) { height:var(--control-height-md); font-size:var(--font-control); }
:global(.dispatch-project-menu .n-base-select-option__content) { min-width:0; white-space:normal!important; overflow-wrap:anywhere; }
.project-search button,.file-name-search button { min-width:58px; padding:0 11px; }
.project-search button { min-height:var(--control-height-md); height:var(--control-height-md); }
.directory-scroll { padding:var(--gap-content) 9px 15px; }
.project-tree,.project-catalogs { margin:0; padding:0; list-style:none; }
.project-catalogs { margin-left:var(--inset-roomy); border-left:var(--border-width) solid var(--theme-border-color); }
.project-node-row { display:flex; align-items:center; min-height:40px; padding:3px var(--gap-compact) 3px var(--space-half); }
.project-toggle { width:25px; height:var(--control-height-xs); display:grid; place-items:center; flex:none; padding:0; border:0; color:var(--text-color-2); background:transparent; }
.project-toggle span { display:block; font-size:21px; line-height:1; transition:transform .15s ease; }
.project-toggle span.expanded { transform:rotate(90deg); }
.project-folder { width:19px; height:13px; margin-right:var(--space-2); }
.project-folder::before { width:9px; }
.project-label { min-width:0; display:flex; align-items:flex-start; flex-direction:column; padding:var(--gap-compact) var(--space-half); border:0; background:transparent; text-align:left; cursor:pointer; }
.project-label strong { max-width:100%; color:var(--text-color-1); overflow-wrap:anywhere; white-space:normal; font-size:var(--font-auxiliary); }
.project-label small { margin-top:var(--space-half); color:var(--text-color-3); font-size:var(--font-auxiliary); }
.directory-message { padding:var(--inset-roomy) var(--space-3); color:var(--muted); text-align:center; font-size:var(--font-auxiliary); }
.selected-directory { display:flex; align-items:center; border-bottom:var(--border-width) solid rgb(var(--primary-color)); }
.selected-directory span { flex:0 0 auto; font-size:var(--font-auxiliary); font-weight:700; letter-spacing:1px; }
.selected-directory strong { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.file-name-search { display:flex; align-items:end; justify-content:space-between; }
.file-name-search > div { width:min(430px,100%); }
.file-name-search label { margin:0; flex:0 0 auto; }
.download-batch-toolbar { display:flex; align-items:center; justify-content:space-between; border-bottom:var(--border-width) solid var(--theme-border-color); }
.download-batch-toolbar > span { color:var(--muted); font-size:var(--font-auxiliary); }
.download-batch-toolbar > span strong { margin:0 var(--batch-count-margin); color:var(--blue); font-size:var(--font-batch-count); font-variant-numeric:tabular-nums; }
.download-batch-toolbar > span small { display:block; color:var(--text-color-1); font-size:inherit; overflow-wrap:anywhere; }
.download-batch-toolbar > div { display:flex; gap:var(--gap-action); }
.download-batch-toolbar button { padding:0 var(--space-3); white-space:nowrap; }
.download-batch-toolbar button:disabled { cursor:not-allowed; }
.dispatch-table-wrap { overflow-x:auto; position:relative; min-height:75px; }
.dispatch-history-panel > .dispatch-table-wrap { min-width:0; padding:var(--space-4); }
.dispatch-loading { position:absolute; z-index:2; inset:0; display:flex; align-items:flex-start; justify-content:center; padding-top:48px; background:rgb(var(--info-color) / .1); color:var(--blue); font-size:var(--font-auxiliary); }.file-download-cell button { white-space:nowrap; cursor:pointer; }.file-download-cell button:disabled { cursor:not-allowed; }.file-download-cell small { min-width:0; overflow:hidden; text-overflow:ellipsis; color:var(--muted); font-size:var(--font-auxiliary); }
.dispatch-download-hint { color:var(--muted); margin:11px var(--inset-compact) 13px; font-size:var(--font-auxiliary); line-height:1.55; }
.download-check-cell { width:100%; display:flex; align-items:center; justify-content:center; }
.download-check-cell input { display:block; margin:auto; accent-color:var(--blue); cursor:pointer; }
.download-check-cell input:disabled { cursor:not-allowed; }
.file-name-cell { white-space:nowrap; }
.file-name-cell strong,.file-name-cell small { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.file-name-cell strong { color:var(--navy); font-size:var(--font-auxiliary); }
.file-name-cell small { max-width:270px; margin-top:var(--space-1); color:var(--text-color-3); font-size:var(--font-auxiliary); }
.file-extension { color:var(--text-color-2); }
:deep(.dispatch-status) { display:inline-flex; padding:var(--space-1) var(--space-2); white-space:nowrap; }
.dispatch-empty-history { min-height:160px; display:flex; align-items:center; justify-content:center; flex-direction:column; padding:30px; color:var(--muted); text-align:center; }
.dispatch-empty-history i { width:var(--empty-icon-size); height:var(--empty-icon-size); display:grid; place-items:center; margin-bottom:var(--gap-content); border-radius:50%; font-style:normal; font-size:18px; }
.dispatch-empty-history strong { color:var(--text-color-2); font-size:var(--font-body); }
.dispatch-empty-history span { margin-top:5px; font-size:var(--font-auxiliary); }
@media (max-width:1000px) {
  .dispatch-workspace { grid-template-columns:1fr; }
}
@media (max-width:560px) {
  .file-name-search { align-items:stretch; flex-direction:column; }
  .file-name-search > div { width:100%; }
  .download-batch-toolbar { align-items:stretch; flex-direction:column; }
  .download-batch-toolbar > div button { flex:1; }
}

/* 与生产指挥中心统一的文件派发视觉层 */
.dispatch-workspace.download-workspace { grid-template-columns:280px minmax(0,1fr); gap:var(--space-3); margin-top:var(--space-3); align-items:stretch; }
.dispatch-workspace>.panel { margin-bottom:0; }
.dispatch-workspace>.panel,.dispatch-history-panel { overflow:hidden; border:var(--border-width) solid var(--theme-border-color); border-radius:var(--panel-radius); box-shadow:var(--theme-shadow); animation:surface-in .44s cubic-bezier(.2,.75,.25,1) both; }
.dispatch-files-panel { animation-delay:.05s!important; }
.panel-title { min-height:var(--panel-heading-height); padding:0 var(--space-4); border-bottom:var(--border-width) solid var(--theme-border-color); background:rgb(var(--container-bg-color)); }
.panel-title>div { gap:var(--gap-action); }
.panel-title h2 { color:var(--text-color-1); }
.panel-title>p { color:var(--text-color-3); font-size:var(--font-auxiliary); }
.dispatch-section-icon { width:27px; height:27px; display:grid; place-items:center; padding:0; color:rgb(var(--info-color)); border:0; border-radius:var(--card-radius); background:rgb(var(--info-color) / .1); font-size:inherit; }
.dispatch-section-icon.green { color:rgb(var(--success-color)); background:rgb(var(--success-color) / .1); }
.project-search,.file-name-search { border-bottom-color:var(--theme-border-color); background:rgb(var(--container-bg-color)); }
.project-search { padding:var(--space-4); gap:var(--space-2); }
.directory-panel { position:relative; display:grid; grid-template-columns:minmax(0,1fr); grid-template-rows:auto auto minmax(0,1fr); min-height:0; }
.directory-panel .panel-title>div,.directory-panel .project-search { min-width:0; }
.directory-scroll { grid-area:3 / 1 / 4 / -1; position:absolute; inset:0; min-height:0; max-height:none; overflow:auto; overscroll-behavior:contain; scrollbar-gutter:stable; }
.project-node-row { border-radius:var(--radius-compact); }
.project-node-row:hover { background:var(--theme-hover-color); }
.project-node-row.selected { background:rgb(var(--container-bg-color)); box-shadow:var(--dispatch-selection-shadow); }
.selected-directory { min-height:39px; padding:var(--space-3) var(--space-4); border-bottom-color:rgb(var(--primary-color)); background:rgb(var(--container-bg-color)); gap:var(--space-2); }
.selected-directory span { color:var(--text-color-3); }
.selected-directory strong { color:rgb(var(--info-color)); font-size:var(--font-auxiliary); }
.file-name-search { padding:var(--space-4); gap:var(--space-2); }
.file-name-search>div { width:min(355px,100%); }
.file-name-search > .with-file-format { width:min(490px,100%); }
.file-format-filter { flex:0 0 122px; }
.file-name-search input { height:var(--control-height-sm); border-color:var(--theme-border-color); border-radius:var(--radius-compact); }
.download-batch-toolbar { min-height:44px; padding:var(--space-3) var(--space-4); border-bottom-color:var(--theme-border-color); background:rgb(var(--container-bg-color)); gap:var(--space-2); }
.download-batch-toolbar button { min-height:var(--batch-button-height); }
.mobile-selection-bar,.mobile-selection-bar-spacer { display:none; }
.file-download-cell { display:inline-flex; align-items:center; gap:var(--space-2); max-width:100%; }
.file-download-cell :deep(.n-button) { flex-shrink:0; }
.file-download-cell button { min-height:29px; padding:var(--space-1) var(--space-2); }
.dispatch-history-panel { margin-top:var(--space-6); }
.dispatch-empty-history i { color:rgb(var(--info-color)); border:0; background:rgb(var(--info-color) / .1); }
@media (max-width:1000px) {
  .dispatch-workspace.download-workspace { grid-template-columns:1fr; }
  .download-workspace .dispatch-files-panel { min-height:0; }
  .directory-panel { display:flex; flex-direction:column; }
  .directory-scroll { position:static; min-height:220px; max-height:410px; flex:0 1 auto; }
}
@media (max-width:680px) {
  .file-name-search { align-items:stretch; gap:var(--space-2); padding:var(--space-4); }
  .download-batch-toolbar { align-items:stretch; gap:var(--space-2); padding:var(--space-3) var(--space-4); }
  .mobile-selection-bar-spacer { display:block; height:calc(72px + env(safe-area-inset-bottom)); }
  .mobile-selection-bar { position:fixed; z-index:950; right:0; bottom:0; left:0; display:grid; grid-template-columns:auto auto minmax(0,1fr); align-items:center; gap:var(--space-2); padding:var(--gap-content) max(var(--space-3),env(safe-area-inset-right)) calc(var(--gap-content) + env(safe-area-inset-bottom)) max(var(--space-3),env(safe-area-inset-left)); border-top:var(--border-width) solid var(--theme-border-color); background:rgb(var(--container-bg-color)); box-shadow:var(--theme-shadow); }
  .mobile-selection-bar>span { min-width:54px; display:flex; align-items:baseline; gap:3px; color:var(--text-color-3); white-space:nowrap; }
  .mobile-selection-bar>span strong { color:rgb(var(--info-color)); font-size:var(--font-title); font-variant-numeric:tabular-nums; }
  .mobile-selection-bar>span small { font-size:var(--font-auxiliary); }
  .mobile-selection-bar button { min-height:44px; padding:0 var(--space-3); white-space:nowrap; }
  .mobile-selection-bar button.primary { min-width:0; display:flex; align-items:center; justify-content:center; gap:var(--gap-compact); }
  .mobile-selection-bar button:disabled { cursor:not-allowed; }
}
@media (prefers-reduced-motion:reduce) {
  .dispatch-workspace>.panel,.dispatch-history-panel { animation:none; }
}
.dispatch-history-scope { margin:0; padding:var(--space-3) var(--space-4); border-bottom:var(--border-width) solid var(--theme-border-color); color:var(--text-color-2); font-size:var(--font-auxiliary); }
@media (max-width:560px) {
  .dispatch-history-panel > .dispatch-table-wrap { padding:var(--space-3); }
}
</style>
