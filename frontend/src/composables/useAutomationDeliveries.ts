import { useQuery } from '@tanstack/vue-query'
import { queryClient } from '../api/queryClient'
import { reportAsyncError } from '../api/browserObservations'
import type { Ref } from 'vue'
import type { ConfirmOptions } from './useConfirm'
import type { EmailDelivery } from '../types/automation'
import { computed, onScopeDispose, ref, watch } from 'vue'
import { getAutomationStatus, listEmailDeliveries, retryEmailDelivery } from '../api/automation'
import { toError } from '../utils/errors'

export function useAutomationDeliveries({ message, error, refresh, isDisposed, confirm }: {
  message: Ref<string>
  error: Ref<string>
  refresh: () => Promise<void>
  isDisposed: () => boolean
  confirm: (options: ConfirmOptions) => Promise<boolean>
}) {
  const pageSize = 10
  const deliverySearch = ref('')
  const queryKey = ['automation', 'delivery-list']
  const statusKey = ['automation', 'status']
  const { data: statusData, isFetching: statusLoading, refetch: refreshStatus, error: statusError } = useQuery({
    queryKey: statusKey, enabled: false, shallow: true,
    queryFn: ({ signal }) => getAutomationStatus(signal),
  }, queryClient)
  let submitted = { page: 1, search: '' }
  const { data, isFetching: deliveryLoading, refetch, error: readError } = useQuery({
    queryKey, enabled: false, gcTime: Infinity,
    queryFn: async ({ signal }) => {
      const { search } = submitted
      let page = submitted.page
      const read = () => listEmailDeliveries({ page, pageSize, search }, { signal })
      let result = await read()
      while (page > Math.max(1, Math.ceil(result.total / pageSize))) {
        signal.throwIfAborted()
        page = Math.max(1, Math.ceil(result.total / pageSize))
        result = await read()
      }
      return { ...result, search }
    },
  }, queryClient)
  onScopeDispose(() => queryClient.removeQueries({ queryKey, exact: true }))
  const deliveries = computed(() => readError.value ? [] : data.value?.items ?? [])
  const deliveryTotal = computed(() => readError.value ? 0 : data.value?.total ?? 0)
  const retryBlocked = computed(() => Boolean(readError.value || statusError.value || deliveryLoading.value || statusLoading.value))
  const deliveryPage = computed(() => data.value?.page ?? 1)
  const appliedDeliverySearch = computed(() => data.value?.search ?? '')
  watch(readError, failure => {
    if (failure && !isDisposed() && failure.name !== 'AbortError') error.value = failure.message
  })
  const selectedDelivery = ref<EmailDelivery | null>(null)
  const resolutionDirty = ref(false)
  const resolutionSaving = ref(false)
  const retrying = new Set<string>()
  const pageCount = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / pageSize)))

  async function loadDeliveries(page = deliveryPage.value, search = appliedDeliverySearch.value) {
    if (isDisposed() || !Number.isSafeInteger(page)) return
    pauseDeliveries()
    submitted = { page: Math.min(Math.max(page, 1), pageCount.value), search: search.trim() }
    error.value = ''
    // The page is filtered, while the exception count covers all deliveries.
    await Promise.all([refetch(), refreshStatus()])
  }

  function searchDeliveries() {
    return loadDeliveries(1, deliverySearch.value)
  }

  function clearDeliverySearch() {
    deliverySearch.value = ''
    return loadDeliveries(1, '')
  }

  function changeDeliveryPage(page: number) {
    if (deliveryLoading.value || page < 1 || page > pageCount.value || page === deliveryPage.value) return
    return loadDeliveries(page)
  }

  async function retry(item: EmailDelivery) {
    if (retryBlocked.value || retrying.has(item.delivery_id) || item.status !== 'failed' || !deliveries.value.includes(item)) return
    retrying.add(item.delivery_id)
    try {
      await retryEmailDelivery(item.delivery_id)
      if (isDisposed()) return
      message.value = '邮件已重新加入发送队列'
      await refresh()
    } catch (caught) {
      const exception = toError(caught)
      if (!isDisposed()) error.value = exception.message
    } finally {
      retrying.delete(item.delivery_id)
    }
  }

  async function openDelivery(item: EmailDelivery) {
    const isSaving = () => resolutionSaving.value
    if (isSaving() || selectedDelivery.value?.delivery_id === item.delivery_id) return
    if (resolutionDirty.value && !await confirm({
      title: '放弃邮件核对？', content: '切换记录将丢弃当前核对结果和依据。',
      positiveText: '放弃修改', negativeText: '继续编辑', closable: false,
    })) return
    if (isDisposed() || isSaving()) return
    resolutionDirty.value = false
    selectedDelivery.value = item
  }

  async function deliveryResolved() {
    resolutionDirty.value = false
    message.value = '核对结果已保存；未接收的邮件仍需单独手动重试。'
    await refresh()
    if (isDisposed()) return
    selectedDelivery.value = deliveries.value.find((item) => item.delivery_id === selectedDelivery.value?.delivery_id) || selectedDelivery.value
  }

  function pauseDeliveries() {
    queryClient.cancelQueries({ queryKey, exact: true }).catch(reportAsyncError)
    queryClient.cancelQueries({ queryKey: statusKey, exact: true }).catch(reportAsyncError)
  }

  return {
    statusData, statusError, statusLoading, retryBlocked, deliveryReadError: readError, deliveries, deliveryPage, deliveryTotal,
    deliveryLoading, deliverySearch, appliedDeliverySearch, searchDeliveries, clearDeliverySearch, selectedDelivery,
    resolutionDirty, resolutionSaving, pageCount, loadDeliveries, changeDeliveryPage, retry, openDelivery,
    deliveryResolved, pauseDeliveries,
  }
}
