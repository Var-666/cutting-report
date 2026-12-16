import type { LocationQueryRaw, RouteRecordName } from 'vue-router'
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
let rememberedId = storedDeviceId()
let defaultDeviceId = ''
let selectedId = rememberedId || defaultDeviceId
let catalog: ProductionLine[] = []
const subscribers = new Set<() => void>()
const switchQueries = new Map<RouteRecordName | null | undefined, () => LocationQueryRaw>()
export const getDeviceId = () => selectedId
export const getDevices = () => catalog
export const subscribeDevices = (listener: () => void) => { subscribers.add(listener); return () => subscribers.delete(listener) }
function notify() { for (const listener of subscribers) listener() }
export function setDeviceCatalog(data: DeviceCatalog) {
  catalog = data.items
  defaultDeviceId = catalog.some(item => item.id === data.default_device_id) ? data.default_device_id : ''
  selectedId = catalog.some((item) => item.id === rememberedId) ? rememberedId : defaultDeviceId
  rememberedId = selectedId
  rememberDevice(selectedId)
  notify()
}
export function selectDevice(id: string) {
  if (!catalog.some((item) => item.id === id)) throw new Error('设备不存在或尚未接入')
  selectedId = id
  rememberedId = id
  rememberDevice(id)
  notify()
}
export function resetDeviceContext() { contextGeneration++; rememberDevice(null); rememberedId = ''; defaultDeviceId = ''; selectedId = defaultDeviceId; catalog = []; switchQueries.clear(); switchGuards.clear(); notify() }
export function deviceUrl(url: string, deviceId = selectedId) {
  if (!/^\/api\/v1\/(workshop|leadership-report|equipment-report|energy-report|analysis|options|projects|ships|reports|alarms)(?:[/?]|$)|^\/api\/v1\/database\/preview(?:[?]|$)/.test(url)) return url
  const [path, query = ''] = url.split('?')
  const values = new URLSearchParams(query)
  if (!values.has('device_id')) {
    if (!deviceId) throw new Error('设备目录尚未加载，请稍后重试')
    values.set('device_id', deviceId)
  }
  return `${path}?${values}`
}

export function registerDeviceSwitchQuery(routeName: RouteRecordName | null | undefined, reader: () => LocationQueryRaw) {
  switchQueries.set(routeName, reader)
  return () => { if (switchQueries.get(routeName) === reader) switchQueries.delete(routeName) }
}
export function deviceSwitchQuery(routeName: RouteRecordName | null | undefined) { return switchQueries.get(routeName)?.() }

const switchGuards = new Map<RouteRecordName | null | undefined, () => boolean | Promise<boolean>>()
export function registerDeviceSwitchGuard(routeName: RouteRecordName | null | undefined, guard: () => boolean | Promise<boolean>) {
  switchGuards.set(routeName, guard)
  return () => { if (switchGuards.get(routeName) === guard) switchGuards.delete(routeName) }
}
export async function allowDeviceSwitch(routeName: RouteRecordName | null | undefined) { return await switchGuards.get(routeName)?.() ?? true }
