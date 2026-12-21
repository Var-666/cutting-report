import { reactive, ref, shallowRef } from 'vue'
import type { DeviceCatalog, ProductionLine } from '../types/devices'
// Only device identifiers and public labels live here; production data stays in reportCache.
const storageKey = 'cutting-report.device-id'
const storageHost: { sessionStorage?: Storage } = globalThis
function storedDeviceId() {
  try { return storageHost.sessionStorage?.getItem(storageKey) || '' }
  catch (error) {
    if (error instanceof DOMException && error.name === 'SecurityError') return ''
    throw new Error('读取设备选择失败', { cause: error })
  }
}
function rememberDevice(id: string | null) {
  try {
    if (id) storageHost.sessionStorage?.setItem(storageKey, id)
    else storageHost.sessionStorage?.removeItem(storageKey)
  } catch (error) {
    // Browser storage restrictions must not prevent device queries or switching.
    if (!(error instanceof DOMException && ['SecurityError', 'QuotaExceededError'].includes(error.name))) {
      throw new Error('保存设备选择失败', { cause: error })
    }
  }
}
let contextGeneration = 0
export const getContextGeneration = () => contextGeneration
const selectedId = ref(storedDeviceId())
const catalog = shallowRef<ProductionLine[]>([])
export const getDeviceId = () => selectedId.value
export const getDevices = () => catalog.value

export const deviceSelection = reactive({
  get id() { return getDeviceId() },
  get items() { return getDevices() },
  ready: false, loading: false, error: '',
})

export function setDeviceCatalog({ items, default_device_id }: DeviceCatalog) {
  catalog.value = items
  if (!items.some(item => item.id === selectedId.value)) {
    selectedId.value = items.some(item => item.id === default_device_id) ? default_device_id : ''
  }
  rememberDevice(selectedId.value)
  deviceSelection.ready = true
}
export function selectDevice(id: string) {
  if (!catalog.value.some(item => item.id === id)) throw new Error('设备不存在或尚未接入')
  selectedId.value = id
  rememberDevice(id)
}
export function resetDeviceContext() {
  contextGeneration++
  rememberDevice(null)
  selectedId.value = ''
  catalog.value = []
  deviceSelection.ready = false
  deviceSelection.loading = false
  deviceSelection.error = ''
}
