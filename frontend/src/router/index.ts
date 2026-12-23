import { toast } from 'vue-sonner'
import { routeLineType } from '../utils/productionLines.ts'
import { queryText } from '../utils/reportRouteState.ts'
import { allowDeviceSwitch } from './deviceSwitch'
import { createRouter, createWebHistory, type RouteLocationNormalized } from 'vue-router'
import { can, endSession, loadSession, roleHome, session, takeSessionPreload } from '../state/session'
import { reportAsyncError } from '../api/browserObservations'
import { generation as preloadGeneration } from '../state/preloadLifecycle'
import { installSessionExpiryRedirect } from '../state/sessionExpiry.ts'
import { cuttingRoutes } from './cuttingRoutes'
import { weldingRoutes } from './weldingRoutes.ts'
import { changeDevice, deviceSelection, loadDevices } from '../state/devices.ts'

const router = createRouter({
  history: createWebHistory(),
  scrollBehavior: (to, from) => {
    if (to.path === from.path && to.name !== 'pdm-statistics') return false
    document.querySelector('#admin-main')?.scrollTo({ top: 0 })
    return { top: 0 }
  },
  routes: [
    {
      path: '/login',
      name: 'login',
      component: () => import('../views/LoginView.vue'),
      meta: { public: true, title: '登录' },
    },
    {
      path: '/admin',
      component: () => import('../layouts/AdminLayout.vue'),
      meta: { role: 'admin' },
      children: [
        { path: '', redirect: '/admin/home' },
        {
          path: 'home',
          name: 'admin-home',
          component: () => import('../views/SystemHomeView.vue'),
          meta: { title: '首页', icon: 'home' },
        },
        {
          path: 'automation',
          name: 'automation',
          component: () => import('../views/AutomationView.vue'),
          meta: { title: '报表推送', icon: 'mail-clock' },
        },
        {
          path: 'cutting/home',
          name: 'cutting-home',
          component: () => import('../views/AdminHomeView.vue'),
          meta: { title: '产线概览', icon: 'dashboard', line: 'cutting' },
        },
        {
          path: 'reports',
          component: () => import('../layouts/ReportsLayout.vue'),
          meta: { title: '生产报表', icon: 'report', line: 'cutting' },
          children: [
            { path: '', redirect: '/admin/reports/leadership' },
            {
              path: 'leadership',
              name: 'leadership-report',
              component: () => import('../views/AdminLeadershipView.vue'),
              meta: { title: '领导报表', icon: 'leadership', keepAlive: true },
            },
            {
              path: 'workshop',
              name: 'workshop-report',
              component: () => import('../views/AdminWorkshopView.vue'),
              meta: { title: '车间报表', icon: 'factory', keepAlive: true },
            },
            {
              path: 'equipment',
              name: 'equipment-report',
              component: () => import('../views/AdminEquipmentView.vue'),
              meta: { title: '设备报表', icon: 'equipment', keepAlive: true },
            },
            { path: 'center', redirect: to => ({ name: 'leadership-report', query: to.query.line ? { line: to.query.line } : {} }) },
          ],
        },
        {
          path: 'alarms',
          name: 'alarm-center',
          component: () => import('../views/AlarmCenterView.vue'),
          meta: { title: '智能告警中心', icon: 'alarm' },
        },
        cuttingRoutes,
        {
          path: 'pdm-statistics',
          name: 'pdm-statistics',
          component: () => import('../views/PdmStatisticsView.vue'),
          meta: { title: 'CSS资料统计', icon: 'report' },
        },
        weldingRoutes,
        {
          path: 'profile-cutting/reports',
          name: 'profile-cutting-report',
          component: () => import('../views/ProfileCuttingReportView.vue'),
          meta: { title: '型材切割生产报表', icon: 'report', line: 'profile_cutting' },
        },
        {
          path: 'marking/reports',
          name: 'marking-report',
          component: () => import('../views/MarkingReportView.vue'),
          meta: { title: '拼板流水线 · 划线机生产报表', icon: 'ruler' },
        },
        {
          path: 'settings',
          component: () => import('../layouts/SettingsLayout.vue'),
          meta: { title: '系统设置', icon: 'settings' },
          children: [
            {
              path: '',
              name: 'settings',
              redirect: '/admin/settings/database',
            },
            {
              path: 'database',
              name: 'database',
              component: () => import('../views/DatabaseView.vue'),
              meta: { title: '数据库', icon: 'database' },
            },
            {
              path: 'database-monitors',
              name: 'database-monitors',
              redirect: { name: 'database' },
            },
            { path: 'report-design', redirect: '/admin/settings' },
            { path: 'automation', redirect: { name: 'automation' } },
            {
              path: 'admins',
              name: 'admin-accounts',
              component: () => import('../views/AdminAccountsView.vue'),
              meta: { title: '权限管理', icon: 'admin' },
            },
            {
              path: 'model-usage',
              name: 'model-usage',
              component: () => import('../views/ModelUsageView.vue'),
              meta: { title: '模型用量', icon: 'sparkles' },
            },
          ],
        },
        { path: 'database', redirect: '/admin/settings/database' },
        { path: 'admins', redirect: '/admin/settings/admins' },
      ],
    },
    {
      path: '/worker',
      component: () => import('../layouts/WorkerLayout.vue'),
      meta: { role: 'worker' },
      children: [
        { path: '', redirect: '/worker/tasks' },
        {
          path: 'tasks',
          name: 'worker-tasks',
          component: () => import('../views/WorkerTasksView.vue'),
          meta: { title: '我的任务确认' },
        },
      ],
    },
    { path: '/', redirect: '/login' },
    { path: '/:pathMatch(.*)*', redirect: '/login' },
  ],
})

let logoutRequested = false

export async function logout() {
  if (logoutRequested) return
  logoutRequested = true
  try {
    // The page's leave guards run before session state is cleared.
    await router.replace({ name: 'login' })
  } finally {
    logoutRequested = false
  }
}

router.beforeEach(async (to, from) => {
  if (logoutRequested && to.name === 'login' && session.user) {
    const signedOut = await endSession()
    if (!signedOut) toast.error('退出登录失败，请重试')
    return signedOut
  }
  await loadSession()

  if (to.meta.public) {
    if (session.user) return roleHome(session.user.role)
    return true
  }

  if (!session.user) {
    return { name: 'login', query: { redirect: to.fullPath } }
  }

  const requiredRole = to.matched.find((record) => record.meta.role)?.meta.role
  if (session.user.role === 'member') {
    if (requiredRole !== 'admin' || !can(String(to.name))) return roleHome()
  } else if (requiredRole && session.user.role !== requiredRole) {
    return roleHome(session.user.role)
  }
  if (requiredRole === 'admin') {
    await loadDevices({ includeLines: true })
    const type = routeLineType(to)
    if (type) {
      const candidates = deviceSelection.items.filter(item => item.type === type)
      const explicit = 'line' in to.query
      const line = explicit
        ? candidates.find(item => item.id === queryText(to.query.line))
        : candidates.find(item => item.id === deviceSelection.id) || candidates.find(item => item.enabled) || candidates[0]
      if (!line && session.user.role === 'member') {
        if (explicit) {
          const query = { ...to.query }
          delete query.line
          return { path: to.path, query, hash: to.hash }
        }
        return true
      }
      if (!line) return { name: 'admin-home', query: { report_line_unavailable: '1' } }
      if (!explicit) return { path: to.path, query: { ...to.query, line: line.id }, hash: to.hash }
      if (from.name === to.name && line.id !== deviceSelection.id && !await allowDeviceSwitch(from.name)) return false
    }
  }
  return true
})

async function preloadInitialPage(to: RouteLocationNormalized) {
  const user = takeSessionPreload()
  if (!user || user.role === 'member') return
  const run = preloadGeneration
  // Admin navigation already loaded the directory to validate the target line.
  const [{ startReportPreload }] = await Promise.all([
    import('../state/reportPreload'),
    user.role === 'worker' ? loadDevices() : undefined,
  ])
  if (run !== preloadGeneration || router.currentRoute.value !== to) return
  if (!deviceSelection.ready || !deviceSelection.id) return
  await startReportPreload(user, to)
}

router.afterEach((to, _from, failure) => {
  if (failure) return
  if (routeLineType(to) && queryText(to.query.line)) changeDevice(queryText(to.query.line))
  if (to.meta.role) preloadInitialPage(to).catch(reportAsyncError)
  document.title = to.meta.title
    ? `${to.meta.title} - 切割生产智能产报系统`
    : '切割生产智能产报系统'
})

installSessionExpiryRedirect(router)

export default router
