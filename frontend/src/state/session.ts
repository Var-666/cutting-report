import { reportAsyncError } from '../api/browserObservations.ts'
import type { User } from '../types/auth'
import type { SystemHealth } from '../types/system'
import { resetDeviceSwitches } from '../router/deviceSwitch'
import { resetDeviceContext } from '../api/deviceContext.ts'
import { reactive } from 'vue'
import { getAuthStatus, logoutAccount } from '../api/auth.ts'
import { getSystemHealth } from '../api/system.ts'
import { stopReportPreload, generation as preloadGeneration } from './preloadLifecycle'
import { deviceSelection, loadDevices } from './devices.ts'

export const session = reactive({
  ready: false,
  setupRequired: false,
  workerDatabaseAuthEnabled: false,
  ssoEnabled: false,
  user: null as User | null,
  systemInfo: null as SystemHealth | null,
  error: '',
})

let loadingPromise: Promise<typeof session> | null = null
let sessionGeneration = 0

function preloadDeviceReports(user: User | null, generation: number) {
  if (!user) { stopReportPreload(); return }
  // Validate the remembered device before any production report warmup starts.
  const run = preloadGeneration
  Promise.all([import('./reportPreload'), loadDevices({ includeLines: user.role === 'admin' })]).then(([{ startReportPreload }]) => {
    if (generation === sessionGeneration && run === preloadGeneration && deviceSelection.ready) return startReportPreload(user)
  }).catch(reportAsyncError)
}

function refreshSystemInfo(generation: number) {
  getSystemHealth().then((info) => {
    if (generation === sessionGeneration) session.systemInfo = info
  }).catch(() => {
    if (generation === sessionGeneration) session.systemInfo = null
  })
}

export async function loadSession({ force = false } = {}) {
  if (session.ready && !force) return session
  if (loadingPromise && !force) return loadingPromise
  const generation = ++sessionGeneration
  if (force) stopReportPreload()
  loadingPromise = (async () => {
    session.error = ''
    try {
      const status = await getAuthStatus()
      if (generation !== sessionGeneration) return session
      session.setupRequired = status.setup_required
      session.workerDatabaseAuthEnabled = Boolean(status.worker_database_auth_enabled)
      session.ssoEnabled = Boolean(status.sso_enabled)
      session.user = status.user
      preloadDeviceReports(status.user, generation)
    } catch (exception) {
      if (generation !== sessionGeneration) return session
      stopReportPreload()
      session.user = null
      session.systemInfo = null
      session.error = exception instanceof Error ? exception.message : String(exception)
      session.ready = true
      loadingPromise = null
      return session
    }
    refreshSystemInfo(generation)
    session.ready = true
    loadingPromise = null
    return session
  })()

  return loadingPromise
}

export async function completeAuthentication(user: User) {
  const generation = ++sessionGeneration
  loadingPromise = null
  stopReportPreload()
  session.user = user
  session.ready = true
  session.setupRequired = false
  session.error = ''
  session.systemInfo = null
  preloadDeviceReports(user, generation)
  refreshSystemInfo(generation)
}

export function expireSession() {
  resetDeviceContext()
  resetDeviceSwitches()
  sessionGeneration += 1
  loadingPromise = null
  stopReportPreload()
  session.user = null
  session.systemInfo = null
  session.error = ''
  session.ready = true
}

export async function endSession() {
  resetDeviceContext()
  resetDeviceSwitches()
  const generation = ++sessionGeneration
  loadingPromise = null
  stopReportPreload()
  session.user = null
  session.systemInfo = null
  try {
    await logoutAccount()
  } finally {
    if (generation === sessionGeneration) session.error = ''
  }
}

export function roleHome(role = session.user?.role) {
  return role === 'worker' ? '/worker/tasks' : '/admin/home'
}
