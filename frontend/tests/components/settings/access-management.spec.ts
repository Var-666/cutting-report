// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import AccessRolesTab from '@/components/settings/AccessRolesTab.vue'
import AccessPersonnelTab from '@/components/settings/AccessPersonnelTab.vue'
import AccessAuditSheet from '@/components/settings/AccessAuditSheet.vue'
import ProductionOverviewCard from '@/components/home/ProductionOverviewCard.vue'
import { session } from '@/state/session'
import type { AccessAudit, AccessCatalog, AccessRole, AssignmentWritable, ChangeRole, SaveRole } from '@/api/generated/types.gen'
import type { Page } from '@/types/api'
import type { HrPerson, User } from '@/types/auth'

enableAutoUnmount(afterEach)

const baseCatalog: AccessCatalog = {
  permissions: [
    { key: 'admin-home', name: '首页', page: 'admin-home' },
    { key: 'cutting-home', name: '切割产线概览', page: 'cutting-home' },
    { key: 'leadership-report', name: '领导报表', page: 'leadership-report' },
    { key: 'workshop-report', name: '车间报表', page: 'workshop-report' },
    { key: 'worker-tasks', name: '我的任务确认', page: 'worker-tasks' },
  ],
  roles: [
    { role_id: 'role-1', name: '生产主管', permissions: ['cutting-home', 'workshop-report'], revision: 3 },
    { role_id: 'role-2', name: '报表专员', permissions: ['leadership-report'], revision: 1 },
  ],
}

const baseUsers: User[] = [
  { user_id: 'admin-me', username: 'me', display_name: '当前管理员', role: 'admin', active: true, auth_source: 'hr_database', group_no: 'G0001', external_id: 'ext-me', can_assign_role: false },
  { user_id: 'admin-local', username: 'emergency', display_name: '本地应急', role: 'admin', active: true, auth_source: 'local', can_assign_role: false },
  { user_id: 'user-hr-admin', username: 'u2', display_name: '李四', role: 'admin', active: true, auth_source: 'hr_database', group_no: 'G1002', company_no: 'C002', external_id: 'ext-2', can_assign_role: true },
  { user_id: 'user-bound', username: 'u1', display_name: '张三', role: 'member', access: baseCatalog.roles[0], active: true, auth_source: 'hr_database', group_no: 'G1001', company_no: 'C001', external_id: 'ext-1', can_assign_role: true },
  { user_id: 'user-worker', username: 'u3', display_name: '王五', role: 'worker', active: true, auth_source: 'hr_database', group_no: 'G1003', company_no: 'C003', external_id: 'ext-3', can_assign_role: true },
]

beforeEach(() => {
  session.user = baseUsers[0]
})

afterEach(() => {
  session.user = null
  vi.restoreAllMocks()
})

async function mountPersonnelTab(overrides: Partial<{
  users: User[]
  catalog: AccessCatalog
  assignRole: ReturnType<typeof vi.fn<(data: AssignmentWritable) => Promise<unknown>>>
  grantAdmin: ReturnType<typeof vi.fn<(externalId: string, pwd: string) => Promise<unknown>>>
  revokeAdmin: ReturnType<typeof vi.fn<(userId: string, pwd: string) => Promise<unknown>>>
  searchHr: ReturnType<typeof vi.fn<(query: string) => Promise<{ items: HrPerson[] }>>>
}> = {}) {
  const users = overrides.users ?? baseUsers
  const catalog = overrides.catalog ?? baseCatalog
  const assignRole = overrides.assignRole ?? vi.fn<(data: AssignmentWritable) => Promise<unknown>>(async () => ({}))
  const grantAdmin = overrides.grantAdmin ?? vi.fn<(externalId: string, pwd: string) => Promise<unknown>>(async () => ({}))
  const revokeAdmin = overrides.revokeAdmin ?? vi.fn<(userId: string, pwd: string) => Promise<unknown>>(async () => ({}))
  const searchHr = overrides.searchHr ?? vi.fn<(query: string) => Promise<{ items: HrPerson[] }>>(async () => ({ items: [] }))

  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: '/',
      component: {
        render: () => h(AccessPersonnelTab, {
          catalog,
          users,
          members: users.filter(u => u.can_assign_role),
          loading: false,
          saving: false,
          assignRole,
          grantAdmin,
          revokeAdmin,
          searchHr,
        }),
      },
    }],
  })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body,
    slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })
  return { wrapper, assignRole, grantAdmin, revokeAdmin, searchHr }
}

test('角色管理支持动态分组、工人权限互斥、保留名与重名校验，并拦截关联人员删除', async () => {
  const createRole = vi.fn<(data: SaveRole) => Promise<AccessRole>>(async data => ({
    role_id: 'role-new',
    name: data.name,
    permissions: data.permissions,
    revision: 1,
  }))
  const updateRole = vi.fn<(id: string, data: ChangeRole) => Promise<AccessRole>>(async (id, data) => ({
    role_id: id,
    ...data,
  }))
  const deleteRole = vi.fn<(id: string, data: { revision: number }) => Promise<unknown>>(async () => ({ deleted: true }))

  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: '/',
      component: {
        render: () => h(AccessRolesTab, {
          catalog: baseCatalog,
          users: baseUsers,
          loading: false,
          saving: false,
          createRole,
          updateRole,
          deleteRole,
        }),
      },
    }],
  })
  await router.push('/')
  const wrapper = mount(WorkspaceProviders, {
    attachTo: document.body,
    slots: { default: () => h(RouterView) },
    global: { plugins: [createPinia(), router] },
  })

  const rows = wrapper.findAll('tbody tr')
  expect(rows).toHaveLength(2)
  expect(rows[0].text()).toContain('1 人')
  expect(rows[0].findAll('button').find(btn => btn.text().includes('删除'))?.attributes('disabled')).toBeDefined()

  await wrapper.findAll('button').find(btn => btn.text().includes('新建角色'))!.trigger('click')
  await flushPromises()

  const nameInput = document.body.querySelector<HTMLInputElement>('input[placeholder*="生产日报"]')!
  nameInput.value = '生产主管'
  nameInput.dispatchEvent(new Event('input'))
  await flushPromises()
  expect(document.body.textContent).toContain('角色名称已存在')

  nameInput.value = '超级管理员'
  nameInput.dispatchEvent(new Event('input'))
  await flushPromises()
  expect(document.body.textContent).toContain('系统保留名称')

  nameInput.value = '巡检员'
  nameInput.dispatchEvent(new Event('input'))
  await flushPromises()

  const checkboxes = Array.from(document.body.querySelectorAll<HTMLButtonElement>('[role="checkbox"]'))
  checkboxes[3].click()
  await flushPromises()
  expect(document.body.textContent).toContain('已选 2 / 5 个页面')

  const permissionText = (name: string) => Array.from(document.querySelectorAll<HTMLElement>('label span'))
    .find(item => item.textContent?.trim() === name)!
  permissionText('车间报表').click()
  await flushPromises()
  expect(checkboxes[3].getAttribute('aria-checked')).toBe('mixed')
  expect(document.body.textContent).toContain('已选 1 / 5 个页面')
  permissionText('我的任务确认').click()
  await flushPromises()
  expect(document.body.textContent).toContain('已自动取消管理端页面')

  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '创建角色')!.click()
  await flushPromises()
  expect(createRole).toHaveBeenCalledWith({ name: '巡检员', permissions: ['worker-tasks'] })
})

test('人员管理默认展示已授权人员、遵守账号保护，支持角色筛选与 HR 检索去重', async () => {
  const searchHr = vi.fn(async () => ({
    items: [
      { external_id: 'ext-2', display_name: '李四（重复检查）', company_no: 'C002', group_no: 'G1002', is_admin: true },
      { external_id: 'ext-new', display_name: '赵六', company_no: 'C999', group_no: 'G9999', is_admin: false },
    ],
  }))
  const { wrapper } = await mountPersonnelTab({ searchHr })

  // Default filter = 已授权人员 (3 admins + 1 custom role member = 4 rows; worker 王五 hidden).
  let rows = wrapper.findAll('tbody tr')
  expect(rows).toHaveLength(4)
  expect(wrapper.text()).not.toContain('王五')
  expect(rows[0].text()).toContain('当前')
  expect(rows[0].findAll('button')).toHaveLength(0)
  expect(rows[1].text()).toContain('受保护')
  expect(rows[1].findAll('button')).toHaveLength(0)

  // Switch filter to 普通工人 -> shows 王五 with 分配权限.
  await wrapper.findAll('[data-slot="role-filter-pill"]').find(btn => btn.text().includes('普通工人'))!.trigger('click')
  rows = wrapper.findAll('tbody tr')
  expect(rows).toHaveLength(1)
  expect(rows[0].text()).toContain('王五')
  expect(rows[0].text()).toContain('分配权限')

  // Switch back to 已授权人员 and run HR search: ext-2 deduplicated, ext-new merged into same table.
  await wrapper.findAll('[data-slot="role-filter-pill"]').find(btn => btn.text().includes('已授权人员'))!.trigger('click')
  await wrapper.get('input[name="personnel_keyword"]').setValue('李')
  await wrapper.get('form[role="search"]').trigger('submit')
  await flushPromises()

  rows = wrapper.findAll('tbody tr')
  expect(rows).toHaveLength(2)
  expect(rows.map(r => r.text()).join('\n')).toContain('李四')
  expect(rows.map(r => r.text()).join('\n')).toContain('赵六')
  expect(rows.map(r => r.text()).join('\n')).toContain('未登录本站')
})

test('人员管理支持管理员降级、撤销、HR 授予管理员、自定义角色解绑与升权拦截', async () => {
  const searchHr = vi.fn(async () => ({
    items: [{ external_id: 'ext-new', display_name: '赵六', company_no: 'C999', group_no: 'G9999', is_admin: false }],
  }))
  const { wrapper, assignRole, grantAdmin, revokeAdmin } = await mountPersonnelTab({ searchHr })

  // 1) Demote HR admin 李四 to custom role via 修改权限 -> requires password + revision.
  const liRow = wrapper.findAll('tbody tr').find(r => r.text().includes('李四'))!
  await liRow.findAll('button').find(btn => btn.text().trim() === '修改权限')!.trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('同时撤销其管理员身份')
  const demotePwd = document.body.querySelector<HTMLInputElement>('input[name="current_admin_password"]')!
  demotePwd.value = 'admin-secret'
  demotePwd.dispatchEvent(new Event('input'))
  await flushPromises()
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '确认保存')!.click()
  await flushPromises()
  expect(assignRole).toHaveBeenCalledWith({
    user_id: 'user-hr-admin',
    expected_role_id: null,
    role_id: 'role-1',
    revision: 3,
    current_password: 'admin-secret',
  })

  // 2) Revoke HR admin 李四 -> requires password.
  await liRow.findAll('button').find(btn => btn.text().trim() === '撤销管理员')!.trigger('click')
  await flushPromises()
  const revokePwd = document.body.querySelector<HTMLInputElement>('input[name="revoke_admin_password"]')!
  revokePwd.value = 'admin-secret'
  revokePwd.dispatchEvent(new Event('input'))
  await flushPromises()
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '确认撤销')!.click()
  await flushPromises()
  expect(revokeAdmin).toHaveBeenCalledWith('user-hr-admin', 'admin-secret')

  // 3) Custom role member 张三: Global Admin option must be disabled (Rule 9: unbind first).
  const zhangRow = wrapper.findAll('tbody tr').find(r => r.text().includes('张三'))!
  await zhangRow.findAll('button').find(btn => btn.text().trim() === '修改权限')!.trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('请先在列表中解除当前自定义角色')
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '取消')!.click()
  await flushPromises()

  // 4) Unbind 张三 -> omits revision, sends role_id: null.
  assignRole.mockClear()
  await zhangRow.findAll('button').find(btn => btn.text().trim() === '解除角色')!.trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('不会删除或停用账号')
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).filter(btn => btn.textContent?.trim() === '解除角色').at(-1)!.click()
  await flushPromises()
  const unbindPayload = assignRole.mock.calls[0][0]
  expect(unbindPayload).toEqual({ user_id: 'user-bound', expected_role_id: 'role-1', role_id: null })
  expect('revision' in unbindPayload).toBe(false)

  // 5) Search HR person 赵六 and grant Global Admin via unified modal -> calls grantAdmin with external_id + password.
  await wrapper.get('input[name="personnel_keyword"]').setValue('赵六')
  await wrapper.get('form[role="search"]').trigger('submit')
  await flushPromises()
  const zhaoRow = wrapper.findAll('tbody tr').find(r => r.text().includes('赵六'))!
  await zhaoRow.findAll('button').find(btn => btn.text().trim() === '分配权限')!.trigger('click')
  await flushPromises()
  const targetSelect = wrapper.findAllComponents({ name: 'AppSelect' }).find(c =>
    c.find('[role="combobox"]').attributes('aria-label') === '目标角色')!
  targetSelect.vm.$emit('update:modelValue', '__admin__')
  await flushPromises()
  const grantPwd = document.body.querySelector<HTMLInputElement>('input[name="current_admin_password"]')!
  grantPwd.value = 'admin-secret'
  grantPwd.dispatchEvent(new Event('input'))
  await flushPromises()
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '确认保存')!.click()
  await flushPromises()
  expect(grantAdmin).toHaveBeenCalledWith('ext-new', 'admin-secret')
  // Search keyword preserved after grant succeeds.
  expect(wrapper.get<HTMLInputElement>('input[name="personnel_keyword"]').element.value).toBe('赵六')
})

test('操作成功后保留当前筛选和分页位置', async () => {
  const manyWorkers: User[] = Array.from({ length: 12 }, (_, idx) => ({
    user_id: `w-${idx + 1}`,
    username: `worker${idx + 1}`,
    display_name: `工人${String(idx + 1).padStart(2, '0')}`,
    role: 'worker',
    active: true,
    auth_source: 'hr_database',
    group_no: `G30${String(idx + 1).padStart(2, '0')}`,
    external_id: `ext-w-${idx + 1}`,
    can_assign_role: true,
  }))
  const { wrapper, assignRole } = await mountPersonnelTab({ users: [...baseUsers, ...manyWorkers] })
  await wrapper.findAll('[data-slot="role-filter-pill"]').find(btn => btn.text().includes('普通工人'))!.trigger('click')
  await wrapper.findAll('button').find(btn => btn.text().trim() === '下一页')!.trigger('click')
  expect(wrapper.text()).toContain('2 / 2')

  await wrapper.findAll('tbody tr')[0].findAll('button').find(btn => btn.text().trim() === '分配权限')!.trigger('click')
  await flushPromises()
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '确认保存')!.click()
  await flushPromises()
  expect(assignRole).toHaveBeenCalledTimes(1)
  // Filter stays on 普通工人 and page stays on page 2.
  expect(wrapper.findAll('[data-slot="role-filter-pill"]').find(btn => btn.text().includes('普通工人'))!.attributes('aria-pressed')).toBe('true')
  expect(wrapper.text()).toContain('2 / 2')
})

test('授权记录抽屉按真实 action 字典展示并支持翻页', async () => {
  const fetchAudits = vi.fn(async (page: number): Promise<Page<AccessAudit>> => ({
    page,
    page_size: 20,
    total: 25,
    items: page === 1
      ? [
          { audit_id: 'a1', actor_id: 'admin-me', actor_name: '当前管理员', action: 'create', subject_id: 'role-1', previous: null, updated: baseCatalog.roles[0], operated_at: '2026-12-22T08:00:00+08:00' },
          { audit_id: 'a2', actor_id: 'admin-me', actor_name: '当前管理员', action: 'unassign', subject_id: 'user-bound', previous: baseCatalog.roles[0], updated: null, operated_at: '2026-12-22T09:00:00+08:00' },
        ]
      : [
          { audit_id: 'a3', actor_id: 'admin-me', actor_name: '当前管理员', action: 'assign', subject_id: 'user-worker', previous: null, updated: baseCatalog.roles[1], operated_at: '2026-12-21T08:00:00+08:00' },
        ],
  }))

  const wrapper = mount(AccessAuditSheet, {
    attachTo: document.body,
    props: { open: false, users: baseUsers, roles: baseCatalog.roles, fetchAudits },
  })
  await wrapper.setProps({ open: true })
  await flushPromises()
  expect(document.body.textContent).toContain('创建角色')
  expect(document.body.textContent).toContain('解除角色')

  fetchAudits.mockRejectedValueOnce(new Error('暂时不可用'))
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '下一页')!.click()
  await flushPromises()
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('仍显示')
  expect(document.querySelector('tbody')?.textContent).toContain('创建角色')
  document.querySelector<HTMLButtonElement>('[role="alert"] button')!.click()
  await flushPromises()
  expect(fetchAudits.mock.calls.map(([page]) => page)).toEqual([1, 2, 2])
  expect(fetchAudits).toHaveBeenLastCalledWith(2, 20, expect.any(AbortSignal))
  expect(document.body.textContent).toContain('分配角色')

  await wrapper.setProps({ open: false })
  fetchAudits.mockRejectedValueOnce(new Error('无法读取最新记录'))
  await wrapper.setProps({ open: true })
  await flushPromises()
  expect(fetchAudits).toHaveBeenLastCalledWith(1, 20, expect.any(AbortSignal))
  expect(document.querySelector('[role="alert"]')?.textContent).toContain('无法读取最新记录')
  expect(document.querySelector('tbody')).toBeNull()
})

test('产线总览卡片在无进入权限时隐藏跳转按钮', () => {
  const wrapper = mount(ProductionOverviewCard, {
    props: {
      canEnter: false,
      row: {
        line: { id: 'line-1', name: '激光切割产线', type: 'cutting', type_name: '切割', source_key: 'production', capabilities: [], home_path: '/admin/cutting/home', enabled: true },
        loading: false,
        preparing: false,
        error: '',
        data: null,
      },
    },
  })
  expect(wrapper.find('[data-slot="card-action"]').exists()).toBe(false)
})
