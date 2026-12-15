<script setup lang="ts">
import type { CuttingStatus } from '../../types/cutting'

defineProps<{ status: CuttingStatus | null; hasError: boolean }>()
</script>

<template>
  <header class="page-heading">
    <div class="dispatch-title"><h1 class="page-heading__title">文件派发</h1><span>切割产线共享</span></div>
    <div class="dispatch-source-status" aria-label="文件派发服务状态">
      <span class="status-indicator" :class="{ ready: status?.can_push }">{{ status?.pdm?.label || (hasError ? '数据源检查失败' : '正在检查数据源') }}</span>
      <span>{{ status?.file_source?.label || (hasError ? '文件服务状态未确认' : '文件服务检查中') }}</span>
      <span>{{ status?.safe_mode ? '安全联调模式' : '生产数据模式' }}</span>
    </div>
  </header>
</template>

<style scoped>
.dispatch-title { display:flex; align-items:center; flex-wrap:wrap; gap:var(--space-2); }
.dispatch-title>span { font-size:var(--font-auxiliary); color:var(--text-color-3); }
.dispatch-source-status { display:flex; flex-wrap:wrap; gap:var(--space-2); margin:var(--space-3) 0 0; }
.dispatch-source-status span { display:inline-flex; align-items:center; gap:var(--gap-compact); padding:var(--space-1) var(--space-2); color:var(--text-color-2); border:var(--border-width) solid var(--theme-border-color); border-radius:var(--radius-pill); background:rgb(var(--container-bg-color)); font-size:var(--font-auxiliary); }
.dispatch-source-status .ready::before { background:rgb(var(--success-color)); }
</style>
