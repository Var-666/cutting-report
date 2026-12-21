<script setup lang="ts">
import StatusBadge from '@/components/common/StatusBadge.vue'
import ReportHeading from '@/components/reports/ReportHeading.vue'
import type { CuttingStatus } from '../../types/cutting'

defineProps<{ status: CuttingStatus | null; hasError: boolean }>()
</script>

<template>
  <header class="page-heading">
    <div class="dispatch-title"><ReportHeading kind="drawings">文件派发</ReportHeading><span>切割产线共享</span></div>
    <div class="flex flex-wrap items-center gap-2" aria-label="文件派发服务状态">
      <StatusBadge :severity="hasError ? 'error' : !status ? 'default' : status.can_query ? 'success' : 'warning'">
        {{ status?.pdm?.label || (hasError ? '数据源检查失败' : '正在检查数据源') }}
      </StatusBadge>
      <StatusBadge :severity="!status ? 'default' : status.can_download ? 'success' : 'warning'">
        {{ status?.file_source?.label || (hasError ? '文件服务状态未确认' : '文件服务检查中') }}
      </StatusBadge>
      <StatusBadge v-if="status" :severity="status.safe_mode ? 'info' : 'default'">
        {{ status.safe_mode ? '安全联调模式' : '生产数据模式' }}
      </StatusBadge>
    </div>
  </header>
</template>

<style scoped>
.dispatch-title { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2); }
.dispatch-title>span { font-size:var(--font-auxiliary); color:var(--text-color-3); }
</style>
