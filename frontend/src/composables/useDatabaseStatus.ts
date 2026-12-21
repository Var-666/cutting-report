import { computed, watch } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { getDatabaseStatus } from '../api/configuration'
import { queryClient } from '../api/queryClient'
import { getDeviceId } from '../state/deviceContext'
import type { DatabaseStatus } from '../types/configuration'
import { formatChineseDateTime } from '../utils/dateDisplay'

export function useDatabaseStatus(readRevision: () => number, applyStatus: (status: DatabaseStatus) => void) {
  const statusKey = ['database-status', getDeviceId()]
  const { data: checked, isPending: statusPending, isFetching: checking, error: statusFailure, refetch: readStatus, dataUpdatedAt } = useQuery({
    queryKey: statusKey, enabled: false,
    queryFn: async ({ signal }) => {
      const revision = readRevision()
      return { revision, status: await getDatabaseStatus(signal) }
    },
  }, queryClient)
  const status = computed(() => checked.value?.status)
  const statusLoading = computed(() => statusPending.value || checking.value)
  const statusError = computed(() => statusFailure.value?.message)
  const statusReadAt = computed(() => formatChineseDateTime(new Date(dataUpdatedAt.value), '--', 'Asia/Shanghai'))
  const dataSources = computed(() => status.value?.data_sources || [])
  const unknownStatus = computed(() => statusLoading.value ? '正在检查' : '状态未知')
  const sourceLabels: Record<string, string> = { demo: '演示数据', sqlserver: 'SQL Server' }
  const sourceName = computed(() => status.value ? sourceLabels[status.value.mode] || '状态未知' : unknownStatus.value)
  const sourceDescription = computed(() => {
    if (status.value?.mode === 'sqlserver') return '生产查询模式'
    return '尚未连接生产库'
  })

  watch(checked, result => {
    if (result && result.revision === readRevision()) applyStatus(result.status)
  })

  async function loadStatus() {
    if (checking.value) await queryClient.cancelQueries({ queryKey: statusKey, exact: true })
    return readStatus()
  }

  return {
    status, statusLoading, statusError, statusReadAt, dataSources, unknownStatus,
    sourceName, sourceDescription, loadStatus,
  }
}
