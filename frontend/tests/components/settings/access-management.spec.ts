// @vitest-environment jsdom
import { enableAutoUnmount, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { h } from 'vue'
import { createMemoryHistory, createRouter, RouterView } from 'vue-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import WorkspaceProviders from '@/layouts/WorkspaceProviders.vue'
import AccessRolesTab from '@/components/settings/AccessRolesTab.vue'
import AccessAssignmentsTab from '@/components/settings/AccessAssignmentsTab.vue'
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
    { role_id: 'role-2', name: '空角色', permissions: ['leadership-report'], revision: 1 },
  ],
}

const baseUsers: User[] = [
  {
    user_id: 'admin-me',
    username: 'me',
    display_name: '当前管理员',
    role: 'admin',
    active: true,
    auth_source: 'hr_database',
    can_assign_role: false,
  },
  {
    user_id: 'user-bound',
    username: 'u1',
    display_name: '张三',
    role: 'member',
    access: baseCatalog.roles[0],
    active: true,
    auth_source: 'hr_database',
    group_no: 'G1001',
    company_no: 'C001',
    external_id: 'ext-1',
    can_assign_role: true,
  },
  {
    user_id: 'user-hr-admin',
    username: 'u2',
    display_name: '李四',
    role: 'admin',
    active: true,
    auth_source: 'hr_database',
    group_no: 'G1002',
    company_no: 'C002',
    external_id: 'ext-2',
    can_assign_role: true,
  },
  {
    user_id: 'user-worker',
    username: 'u3',
    display_name: '王五',
    role: 'worker',
    active: true,
    auth_source: 'hr_database',
    group_no: 'G1003',
    company_no: 'C003',
    external_id: 'ext-3',
    can_assign_role: true,
  },
]

beforeEach(() => {
  session.user = baseUsers[0]
})

afterEach(() => {
  session.user = null
  vi.restoreAllMocks()
})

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

  // role-1 has 1 member bound, so its delete button must be disabled.
  const rows = wrapper.findAll('tbody tr')
  expect(rows).toHaveLength(2)
  expect(rows[0].text()).toContain('1 人')
  const boundDelete = rows[0].findAll('button').find(btn => btn.text().includes('删除'))
  expect(boundDelete?.attributes('disabled')).toBeDefined()

  // Open create drawer.
  await wrapper.findAll('button').find(btn => btn.text().includes('新建角色'))!.trigger('click')
  await flushPromises()

  const nameInput = document.body.querySelector<HTMLInputElement>('input[placeholder*="生产日报"]')!
  // Duplicate name blocked.
  nameInput.value = '生产主管'
  nameInput.dispatchEvent(new Event('input'))
  await flushPromises()
  expect(document.body.textContent).toContain('角色名称已存在')

  // Reserved name blocked.
  nameInput.value = '超级管理员'
  nameInput.dispatchEvent(new Event('input'))
  await flushPromises()
  expect(document.body.textContent).toContain('系统保留名称')

  nameInput.value = '报表专员'
  nameInput.dispatchEvent(new Event('input'))
  await flushPromises()

  // Click group select-all for 生产报表.
  const checkboxes = Array.from(document.body.querySelectorAll<HTMLButtonElement>('[role="checkbox"]'))
  // Order: home group, admin-home, cutting-home, reports group, leadership, workshop, worker-tasks
  checkboxes[3].click()
  await flushPromises()
  expect(document.body.textContent).toContain('已选 2 / 5 个页面')

  // Toggle worker-tasks -> clears management permissions.
  checkboxes[checkboxes.length - 1].click()
  await flushPromises()
  expect(document.body.textContent).toContain('已自动取消管理端页面')
  expect(document.body.textContent).toContain('已选 1 / 5 个页面')

  // Submit worker-only role.
  const submitBtn = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '创建角色')!
  submitBtn.click()
  await flushPromises()
  expect(createRole).toHaveBeenCalledWith({
    name: '报表专员',
    permissions: ['worker-tasks'],
  })
})

test('人员授权按 external_id 匹配 HR 人员，降级管理员要求密码，解除省略 revision', async () => {
  const assignRole = vi.fn<(data: AssignmentWritable) => Promise<unknown>>(async () => ({}))
  const hrItems: HrPerson[] = [
    { external_id: 'ext-2', display_name: '李四（同名不同工号检查）', company_no: 'C002', group_no: 'G1002', is_admin: true },
    { external_id: 'ext-new', display_name: '赵六', company_no: 'C999', group_no: 'G9999', is_admin: false },
  ]
  const searchHr = vi.fn(async () => ({ items: hrItems }))

  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{
      path: '/',
      component: {
        render: () => h(AccessAssignmentsTab, {
          catalog: baseCatalog,
          users: baseUsers,
          members: baseUsers.filter(u => u.can_assign_role),
          loading: false,
          saving: false,
          assignRole,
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

  // Search HR directory.
  await wrapper.get('input[name="assignment_keyword"]').setValue('李四')
  await wrapper.findAll('button').find(btn => btn.text().includes('搜索 HR 人员'))!.trigger('click')
  await flushPromises()

  // Pick ext-2 (matched HR admin): must use user_id, prompt password, send revision.
  const hrButtons = wrapper.findAll('button').filter(btn => btn.text().trim() === '分配角色')
  await hrButtons[0].trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('同时撤销其管理员身份')

  const pwdInput = document.body.querySelector<HTMLInputElement>('input[name="current_admin_password"]')!
  pwdInput.value = 'secret-pass'
  pwdInput.dispatchEvent(new Event('input'))
  await flushPromises()

  const confirmBtn = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '确认授权')!
  confirmBtn.click()
  await flushPromises()

  expect(assignRole).toHaveBeenCalledWith({
    user_id: 'user-hr-admin',
    expected_role_id: null,
    role_id: 'role-1',
    revision: 3,
    current_password: 'secret-pass',
  })

  // Unbind user-bound -> must clear keyword filter first, then omit revision and send role_id: null.
  assignRole.mockClear()
  await wrapper.get('input[name="assignment_keyword"]').setValue('')
  await flushPromises()
  const unbindTrigger = wrapper.findAll('tbody tr')[1].findAll('button').find(btn => btn.text().trim() === '解除')!
  await unbindTrigger.trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('不会删除或停用账号')

  const confirmUnbind = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '解除角色')!
  confirmUnbind.click()
  await flushPromises()

  const lastPayload = assignRole.mock.calls[0][0]
  expect(lastPayload).toEqual({
    user_id: 'user-bound',
    expected_role_id: 'role-1',
    role_id: null,
  })
  expect('revision' in lastPayload).toBe(false)
})

test('授权记录抽屉按真实 action 字典展示并支持翻页', async () => {
  const fetchAudits = vi.fn(async (page: number): Promise<Page<AccessAudit>> => ({
    page,
    page_size: 20,
    total: 25,
    items: page === 1
      ? [
          {
            audit_id: 'a1',
            actor_id: 'admin-me',
            actor_name: '当前管理员',
            action: 'create',
            subject_id: 'role-1',
            previous: null,
            updated: baseCatalog.roles[0],
            operated_at: '2026-12-22T08:00:00+08:00',
          },
          {
            audit_id: 'a2',
            actor_id: 'admin-me',
            actor_name: '当前管理员',
            action: 'unassign',
            subject_id: 'user-bound',
            previous: baseCatalog.roles[0],
            updated: null,
            operated_at: '2026-12-22T09:00:00+08:00',
          },
        ]
      : [
          {
            audit_id: 'a3',
            actor_id: 'admin-me',
            actor_name: '当前管理员',
            action: 'assign',
            subject_id: 'user-worker',
            previous: null,
            updated: baseCatalog.roles[1],
            operated_at: '2026-12-21T08:00:00+08:00',
          },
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
  expect(document.body.textContent).toContain('生产主管')
  expect(document.body.textContent).toContain('张三')

  const nextBtn = Array.from(document.body.querySelectorAll<HTMLButtonElement>('button')).find(btn => btn.textContent?.trim() === '下一页')!
  nextBtn.click()
  await flushPromises()
  expect(fetchAudits).toHaveBeenLastCalledWith(2, 20, expect.any(AbortSignal))
  expect(document.body.textContent).toContain('分配角色')
  expect(document.body.textContent).toContain('王五')
})

test('产线总览卡片在无进入权限时隐藏跳转按钮', () => {
  const wrapper = mount(ProductionOverviewCard, {
    props: {
      canEnter: false,
      row: {
        line: {
          id: 'line-1',
          name: '激光切割产线',
          type: 'cutting',
          type_name: '切割',
          source_key: 'production',
          capabilities: [],
          home_path: '/admin/cutting/home',
          enabled: true,
        },
        loading: false,
        preparing: false,
        error: '',
        data: null,
      },
    },
  })
  expect(wrapper.find('[data-slot="card-action"]').exists()).toBe(false)
  expect(wrapper.find('.is-clickable').exists()).toBe(false)
})
