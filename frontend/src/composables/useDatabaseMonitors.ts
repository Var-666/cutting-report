import { computed, ref, shallowRef, watch } from 'vue'
import { useMutation, useQuery } from '@tanstack/vue-query'
import { queryClient } from '@/api/queryClient'
import {
  deleteDatabaseMonitor,
  listDatabaseMonitorIncidents,
  listDatabaseMonitors,
  saveDatabaseMonitor,
} from '@/api/databaseMonitors'
import type { DatabaseMonitor, DatabaseMonitorInput } from '@/api/generated/types.gen'

export type MonitorReach = 'healthy' | 'suspect' | 'down' | 'recovering' | 'unknown' | 'paused' | 'unmonitored'

export const MONITOR_REACH_LABELS: Record<MonitorReach, string> = {
  healthy: '端口可达',
  suspect: '异常待确认',
  down: '连接不可用',
  recovering: '恢复确认中',
  unknown: '状态未知',
  paused: '已暂停',
  unmonitored: '未监控',
}

export function useDatabaseMonitors() {
  const queryKey = ['database-monitors']
  const requestedPage = ref(1)

  const { data, dataUpdatedAt, isFetching: loading, error: readError, refetch } = useQuery({
    queryKey: [...queryKey, requestedPage],
    queryFn: async ({ signal }) => {
      const [targets, history] = await Promise.all([
        listDatabaseMonitors({ signal }),
        listDatabaseMonitorIncidents(requestedPage.value, { signal }),
      ])
      return { targets, history }
    },
    refetchInterval: 15_000,
    refetchIntervalInBackground: false,
  }, queryClient)

  const shown = shallowRef(data.value)
  watch(data, value => { if (value) shown.value = value })

  const items = computed(() => shown.value?.targets.items ?? [])
  const timezone = computed(() => shown.value?.targets.timezone ?? 'Asia/Shanghai')
  const incidents = computed(() => shown.value?.history.items ?? [])
  const total = computed(() => shown.value?.history.total ?? 0)
  const page = computed(() => shown.value?.history.page ?? 1)
  const error = computed(() => readError.value?.message ?? '')
  const now = computed(() => dataUpdatedAt.value / 1000 || Date.now() / 1000)

  const byEndpoint = computed(() => {
    const map = new Map<string, DatabaseMonitor>()
    for (const item of items.value) {
      map.set(`${item.ip.trim().toLowerCase()}:${item.port}`, item)
    }
    return map
  })

  function reachOf(monitor: DatabaseMonitor | undefined): MonitorReach {
    if (!monitor) return 'unmonitored'
    if (!monitor.enabled) return 'paused'
    if (error.value || monitor.last_checked_at === null || now.value - monitor.last_checked_at > 180) return 'unknown'
    return monitor.state
  }

  function matchEndpoint(host: string, port: number) {
    if (!host.trim()) return undefined
    return byEndpoint.value.get(`${host.trim().toLowerCase()}:${port}`)
  }

  function load(target = page.value) {
    if (loading.value) return
    if (target === requestedPage.value) return refetch()
    requestedPage.value = target
  }

  const { mutateAsync: write, isPending: busy } = useMutation({
    mutationKey: queryKey,
    mutationFn: async ({ input, id }: { input: DatabaseMonitorInput; id?: string } | { input?: never; id: string }) => {
      if (input) await saveDatabaseMonitor(input, id)
      else await deleteDatabaseMonitor(id)
    },
    onSuccess: async () => {
      await queryClient.cancelQueries({ queryKey })
      await queryClient.invalidateQueries({ queryKey })
    },
  }, queryClient)

  return {
    items,
    timezone,
    incidents,
    total,
    page,
    error,
    loading,
    busy,
    now,
    load,
    write,
    reachOf,
    matchEndpoint,
  }
}
