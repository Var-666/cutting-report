import { reactive, ref, type Ref } from 'vue'
import { getCuttingStatus, listCuttingMachines } from '../api/dispatch'
import type { ReadOptions } from '../types/api'
import type { CuttingMachine, CuttingStatus } from '../types/cutting'
import { toError } from '../utils/errors'

const STATUS_CHECK_TIMEOUT_MS = 30_000

export function useCuttingDispatchStatus({ pageActive, activation, showNotice }: {
  pageActive: Readonly<Ref<boolean>>
  activation: () => number
  showNotice: (message: string, type: 'error') => void
}) {
  const dispatchForm = reactive({ machineIp: '' })
  const systemStatus = ref<CuttingStatus | null>(null)
  const statusLoading = ref(false)
  const statusError = ref('')
  const machines = ref<CuttingMachine[]>([])

  let statusController: AbortController | null = null

  function machineName(machineIp: string) {
    const names: Record<string, string> = {
      '10.147.1.40': '20kW 切割机',
      '10.147.1.38': '30kW 切割机',
      '10.147.1.85': '40kW 切割机',
    }
    return names[machineIp] || machines.value.find((machine) => machine.machine_ip === machineIp)?.server_name || '未命名机床'
  }

  async function loadMachines({ signal }: ReadOptions = {}) {
    if (!systemStatus.value?.magic_box.configured) {
      machines.value = []
      dispatchForm.machineIp = ''
      return
    }
    try {
      const data = await listCuttingMachines({ signal })
      if (signal?.aborted || !pageActive.value) return
      machines.value = data.items
    } catch (caught) {
      const error = toError(caught)
      if (signal?.aborted || !pageActive.value || error.name === 'AbortError') return
      machines.value = systemStatus.value.magic_box.machine_ips.map((machineIp) => ({
        machine_ip: machineIp,
        online: false,
        configured: true,
      }))
      showNotice(`机床在线状态读取失败：${error.message}。仍可选择派发白名单中的机床。`, 'error')
    }
    if (!dispatchForm.machineIp) dispatchForm.machineIp = machines.value[0]?.machine_ip ?? ''
    else if (!machines.value.some(machine => machine.machine_ip === dispatchForm.machineIp)) dispatchForm.machineIp = ''
  }

  async function loadRuntimeStatus({ signal, force = true }: ReadOptions = {}) {
    if (!pageActive.value || signal?.aborted) return
    statusController?.abort()
    const controller = new AbortController()
    statusController = controller
    const sequence = activation()
    const isCurrent = () => pageActive.value && sequence === activation() && statusController === controller
    const cancel = () => controller.abort()
    signal?.addEventListener('abort', cancel, { once: true })
    let timedOut = false
    const didTimeOut = () => timedOut
    const timer = window.setTimeout(() => {
      timedOut = true
      controller.abort()
    }, STATUS_CHECK_TIMEOUT_MS)
    statusLoading.value = true
    statusError.value = ''
    try {
      const data = await getCuttingStatus('push', { signal: controller.signal, force })
      if (controller.signal.aborted || !isCurrent()) return
      systemStatus.value = data
      window.clearTimeout(timer)
      statusLoading.value = false
      await loadMachines({ signal: controller.signal })
    } catch (caught) {
      const error = toError(caught)
      if (signal?.aborted || !isCurrent()) return
      if (didTimeOut() || error.name !== 'AbortError') {
        systemStatus.value = null
        statusError.value = didTimeOut()
          ? '文件派发状态检查超时（30秒），项目目录可继续浏览，请重新检查后再派发。'
          : `文件派发状态检查失败：${error.message}`
      }
    } finally {
      window.clearTimeout(timer)
      signal?.removeEventListener('abort', cancel)
      if (statusController === controller) {
        statusLoading.value = false
        statusController = null
      }
    }
  }

  function cancelStatusRead() {
    statusController?.abort()
    statusController = null
    statusLoading.value = false
  }

  return {
    dispatchForm, systemStatus, statusLoading, statusError, machines, machineName, loadRuntimeStatus, cancelStatusRead,
  }
}
