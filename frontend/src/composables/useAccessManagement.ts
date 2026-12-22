import { computed, onScopeDispose, ref, shallowRef } from 'vue'
import { assignAccessRole, createAccessRole, deleteAccessRole, getAccessAudits, getAccessCatalog, updateAccessRole } from '../api/access'
import { listUserAccounts, searchHrPeople } from '../api/auth'
import type { AccessCatalog, AccessRole, AssignmentWritable, ChangeRole, RemoveRole, SaveRole } from '../api/generated/types.gen'
import type { User } from '../types/auth'

// No administrator password is retained in reactive state or query keys.
export function useAccessManagement() {
  const catalog = shallowRef<AccessCatalog>({ roles: [], permissions: [] })
  const users = shallowRef<User[]>([])
  const loading = ref(false)
  const saving = ref(false)
  const members = computed(() => users.value.filter(user => user.can_assign_role))
  const refreshError = ref('')
  let current: AbortController | undefined
  let disposed = false
  onScopeDispose(() => {
    disposed = true
    current?.abort()
  })

  async function refresh() {
    current?.abort()
    const request = new AbortController()
    current = request
    loading.value = true
    refreshError.value = ''
    try {
      const [roles, people] = await Promise.all([getAccessCatalog(request.signal), listUserAccounts(request.signal)])
      if (current !== request || request.signal.aborted) return
      catalog.value = roles
      users.value = people.items
    } finally {
      if (current === request) loading.value = false
    }
  }

  async function save<T>(action: () => Promise<T>) {
    if (saving.value) throw new Error('授权变更处理中')
    saving.value = true
    try {
      const result = await action()
      if (!disposed) {
        try {
          await refresh()
        } catch (error) {
          if (!(error instanceof DOMException && error.name === 'AbortError')) {
            refreshError.value = '变更已保存，请刷新权限列表'
          }
        }
      }
      return result
    } finally {
      saving.value = false
    }
  }

  return {
    catalog, users, members, loading, saving, refreshError, refresh, searchHrPeople, getAccessAudits,
    create: (data: SaveRole) => save(() => createAccessRole(data)),
    update: (id: AccessRole['role_id'], data: ChangeRole) => save(() => updateAccessRole(id, data)),
    remove: (id: AccessRole['role_id'], data: RemoveRole) => save(() => deleteAccessRole(id, data)),
    assign: (data: AssignmentWritable) => save(() => assignAccessRole(data)),
  }
}
