<script setup lang="ts">
import { ChevronDown, ChevronUp } from '@lucide/vue'
import { ref, watch } from 'vue'
import AppPagination from '@/components/common/AppPagination.vue'
import AppReportTable from '@/components/common/AppReportTable.vue'
import type { DatabaseMonitorIncident } from '@/api/generated/types.gen'
import { formatUnixSeconds } from '@/utils/dateDisplay'

const props = defineProps<{
  incidents: DatabaseMonitorIncident[]
  total: number
  page: number
  loading: boolean
  timezone: string
  now: number
}>()
defineEmits<{ pageChange: [page: number] }>()

const openIncidents = ref<DatabaseMonitorIncident[]>([])
const expanded = ref(false)

watch(
  () => props.incidents,
  list => {
    openIncidents.value = list.filter(item => item.ended_at === null)
    if (openIncidents.value.length > 0) expanded.value = true
  },
  { immediate: true },
)

const endLabels = { recovered: '已恢复', paused: '已暂停监控', changed: '目标已变更', deleted: '已删除监控' }
const columns = [
  { key: 'c0', title: '监控名称', align: 'left' },
  { key: 'c1', title: 'IP / 端口', className: 'code-column', align: 'left' },
  { key: 'c2', title: '故障开始', align: 'left' },
  { key: 'c3', title: '结束时间', align: 'left' },
  { key: 'c4', title: '持续时长', align: 'right' },
  { key: 'c5', title: '状态', align: 'left' },
  { key: 'c6', title: '失败原因', align: 'left' },
] as const

function duration(item: DatabaseMonitorIncident) {
  const minutes = Math.max(0, Math.floor(((item.ended_at ?? props.now) - item.started_at) / 60))
  return minutes < 60 ? `${minutes} 分钟` : `${Math.floor(minutes / 60)} 小时 ${minutes % 60} 分钟`
}
</script>

<template>
  <div class="fault-strip border-t border-border">
    <button
      type="button"
      data-slot="fault-strip-toggle"
      class="flex w-full items-center justify-between gap-3 px-5 py-2.5 text-left text-[12px] transition-colors hover:bg-foreground/[0.025] focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <span class="inline-flex min-w-0 items-center gap-2">
        <span
          class="size-[6px] shrink-0 rounded-full"
          :class="openIncidents.length ? 'bg-(--home-err)' : 'bg-(--home-ok)'"
          aria-hidden="true"
        />
        <template v-if="openIncidents.length">
          <strong class="font-semibold text-(--home-err-text)">{{ openIncidents.length }} 条连接异常</strong>
          <span class="truncate text-muted-foreground">· {{ openIncidents[0].name }} {{ openIncidents[0].ip }}:{{ openIncidents[0].port }}</span>
        </template>
        <span v-else class="text-muted-foreground">当前无故障</span>
      </span>
      <span class="inline-flex shrink-0 items-center gap-1 text-muted-foreground">
        <span>{{ expanded ? '收起历史' : (total > 0 ? `查看历史（${total}）` : '查看历史') }}</span>
        <ChevronUp v-if="expanded" class="size-3.5" />
        <ChevronDown v-else class="size-3.5" />
      </span>
    </button>

    <div v-if="expanded" class="border-t border-border bg-card">
      <AppReportTable
        :columns="columns"
        :items="incidents"
        :loading="loading"
        :paginate="false"
        :total="total"
        :row-key="item => item.incident_id"
        aria-label="数据库故障记录"
      >
        <template #c0="{ row }"><span class="font-medium text-foreground">{{ row.name }}</span></template>
        <template #c1="{ row }">{{ row.ip }}:{{ row.port }}</template>
        <template #c2="{ row }">{{ formatUnixSeconds(row.started_at, timezone) }}</template>
        <template #c3="{ row }">{{ formatUnixSeconds(row.ended_at, timezone) }}</template>
        <template #c4="{ row }">
          <span :class="row.ended_at === null ? 'font-semibold text-(--home-err-text)' : 'text-muted-foreground'">{{ duration(row) }}</span>
        </template>
        <template #c5="{ row }">
          <span class="inline-flex items-center gap-1.5 text-[12px]" :class="row.ended_at === null ? 'font-medium text-(--home-err-text)' : 'text-muted-foreground'">
            <span class="size-[6px] rounded-full" :class="row.ended_at === null ? 'bg-(--home-err)' : 'bg-muted-foreground/50'" aria-hidden="true" />
            {{ row.ended_at ? endLabels[row.end_reason || 'recovered'] : '故障中' }}
          </span>
        </template>
        <template #c6="{ row }"><span class="text-muted-foreground">{{ row.last_error || '—' }}</span></template>
        <template #empty><span class="text-muted-foreground">暂无故障记录</span></template>
      </AppReportTable>
      <div v-if="total > 10" class="border-t border-border px-5 py-2.5">
        <AppPagination :page="page" :page-size="10" :total="total" :disabled="loading" @page="$emit('pageChange', $event)" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.fault-strip {
  background: light-dark(#fafafa, #18181b);
}
</style>
