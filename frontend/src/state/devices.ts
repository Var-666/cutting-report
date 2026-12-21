import { getDeviceCatalog, getProductionLines } from '../api/devices.ts'
import { deviceSelection, getContextGeneration, resetDeviceContext, selectDevice, setDeviceCatalog } from './deviceContext'
import { stopReportPreload } from './preloadLifecycle'

export { deviceSelection }

let loading: Promise<void> | null = null
let includesLines = false

export function resetDevices() {
  loading = null
  includesLines = false
  resetDeviceContext()
}

export async function loadDevices({ force = false, includeLines = includesLines } = {}) {
  if (deviceSelection.ready && !force && (!includeLines || includesLines)) return
  if (loading) return loading
  deviceSelection.loading = true
  deviceSelection.error = ''
  const run = getContextGeneration()
  loading = (includeLines ? getProductionLines() : getDeviceCatalog()).then((data) => {
    if (run !== getContextGeneration()) return
    setDeviceCatalog(data)
    includesLines = includeLines
  }).catch((error) => {
    if (run !== getContextGeneration()) return
    deviceSelection.error = error.message
  }).finally(() => {
    if (run === getContextGeneration()) { deviceSelection.loading = false; loading = null }
  })
  return loading
}
export function changeDevice(id: string) {
  if (id === deviceSelection.id) return
  // End preload chains and abort shared reads before pages remount for the new scope.
  stopReportPreload()
  selectDevice(id)
}
