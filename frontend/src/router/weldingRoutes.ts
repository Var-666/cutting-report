import type { RouteRecordRaw } from 'vue-router'

export const weldingRoutes: RouteRecordRaw = {
  path: 'welding',
  component: () => import('../layouts/WeldingLayout.vue'),
  meta: { line: 'welding' },
  children: [
    { path: '', redirect: '/admin/welding/home' },
    { path: 'home', name: 'welding-home', component: () => import('../views/WeldingHomeView.vue'), meta: { title: '产线概览', icon: 'home' } },
    { path: 'reports', name: 'welding-report', component: () => import('../views/WeldingReportView.vue'),
      meta: { title: '生产统计报表', icon: 'report' } },
    { path: 'reports/daily', redirect: to => ({ name: 'welding-report', query: to.query }) },
    { path: 'reports/:section(parts|jobs|equipment)', redirect: to => {
      const { start, end, device_no, project_no } = to.query
      return { name: 'welding-report', params: {}, query: { start, end, device_no, project_no } }
    } },
    { path: 'analysis', redirect: to => ({ name: 'welding-report', query: to.query }) },
  ],
}
