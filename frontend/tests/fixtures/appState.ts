import { expireSession, session } from '@/state/session'

export function resetAppState() {
  expireSession()
  session.ready = false
  session.setupRequired = false
  session.workerDatabaseAuthEnabled = false
  session.ssoEnabled = false
}
