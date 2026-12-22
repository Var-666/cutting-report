import { expireSession, session } from '@/state/session'

export function resetAppState() {
  expireSession()
  session.ready = false
  session.setupRequired = false
  session.workerDatabaseAuthEnabled = false
  session.ssoEnabled = false
}

export function setAdminSession() {
  session.user = { user_id: 'admin-1', role: 'admin', username: 'admin', display_name: '管理员', active: true }
}

export function setMemberSession(...permissions: string[]) {
  session.ready = true
  session.user = {
    user_id: 'reader', role: 'member', username: 'reader', display_name: '成员', active: true,
    access: { role_id: 'role1', name: '报表查询', permissions, revision: 1 },
  }
}
