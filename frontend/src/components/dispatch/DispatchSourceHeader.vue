<script setup lang="ts">
import type { CuttingStatus } from '../../types/cutting'

defineProps<{ status: CuttingStatus | null; hasError: boolean }>()
</script>

<template>
  <header class="page-heading">
    <div class="dispatch-title"><h1 class="page-heading__title">文件派发</h1><span>切割产线共享</span></div>
    <div class="dispatch-source-status" aria-label="文件派发服务状态">
      <span><i :class="{ ready: status?.can_push }"></i>{{ status?.pdm?.label || (hasError ? '数据源检查失败' : '正在检查数据源') }}</span>
      <span>{{ status?.file_source?.label || (hasError ? '文件服务状态未确认' : '文件服务检查中') }}</span>
      <span>{{ status?.safe_mode ? '安全联调模式' : '生产数据模式' }}</span>
    </div>
  </header>
</template>

<style scoped>
.dispatch-title { display:flex; align-items:center; flex-wrap:wrap; gap:8px; }
.dispatch-title>span { font-size:var(--font-auxiliary); color:var(--text-color-3); }
.dispatch-source-status { display:flex; flex-wrap:wrap; gap:8px; margin:12px 0 0; }
.dispatch-source-status span { display:inline-flex; align-items:center; gap:6px; padding:4px 8px; color:var(--text-color-2); border:1px solid var(--theme-border-color); border-radius:999px; background:rgb(var(--container-bg-color)); font-size:var(--font-auxiliary); }
.dispatch-source-status i { width:7px; height:7px; display:inline-block; flex:0 0 auto; border-radius:50%; background:rgb(var(--warning-color)); box-shadow:var(--theme-shadow); }
.dispatch-source-status i.ready { background:rgb(var(--success-color)); box-shadow:var(--theme-shadow); }
</style>
