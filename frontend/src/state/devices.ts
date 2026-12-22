import { session } from './session'
import { getDeviceCatalog, getProductionLines } from '../api/devices.ts'
import { deviceSelection, getContextGeneration, resetDeviceContext, selectDevice, setDeviceCatalog } from './deviceContext'
import { stopReportPreload } from './preloadLifecycle'

export { deviceSelection }

interface DirectoryLoad {
  includeLines: boolean
  force: boolean
  promise: Promise<void>
}

let loading: DirectoryLoad | null = null
let includesLines = false

export function resetDevices() {
  loading = null
  includesLines = false
  resetDeviceContext()
}

export async function loadDevices({ force = false, includeLines = false } = {}) {
  if (loading) {
    loading.includeLines ||= includeLines
    loading.force ||= force
    return loading.promise
  }
  if (deviceSelection.ready && !force && (!includeLines || includesLines)) return
  const run = getContextGeneration()
  const request = { includeLines: includeLines || includesLines, force, promise: Promise.resolve() }
  loading = request
  deviceSelection.loading = true
  deviceSelection.error = ''
  request.promise = (async () => {
    try {
      // Coalesce upgrades during a read and publish only the strongest requested directory.
      while (run === getContextGeneration()) {
        const { includeLines, force } = request
        try {
          const data = await (includeLines && session.user?.role !== 'member' ? getProductionLines() : getDeviceCatalog(includeLines))
          if (run !== getContextGeneration()) return
          if (includeLines !== request.includeLines || force !== request.force) continue
          setDeviceCatalog(data)
          includesLines = includeLines
        } catch (error) {
          if (run !== getContextGeneration()) return
          if (includeLines !== request.includeLines || force !== request.force) continue
          deviceSelection.error = error instanceof Error ? error.message : String(error)
        }
        return
      }
    } finally {
      if (loading === request) {
        loading = null
        deviceSelection.loading = false
      }
    }
  })()
  return request.promise
}

export function changeDevice(id: string) {
  if (id === deviceSelection.id) return
  // End preload chains and abort shared reads before pages remount for the new scope.
  stopReportPreload()
  selectDevice(id)
}
