import type { RouteRecordRaw } from 'vue-router'

export const weldingRoutes: RouteRecordRaw = {
  path: 'welding',
  meta: { line: 'welding' },
  children: [
    { path: '', redirect: { name: 'welding-report' } },
    { path: 'home', redirect: { name: 'welding-report' } },
    { path: 'reports', name: 'welding-report', component: () => import('../views/WeldingReportView.vue'),
      meta: { title: '焊接生产报表', icon: 'report' } },
    { path: 'reports/history', name: 'welding-report-history', component: () => import('../views/ReportCenterView.vue'),
      props: { historyOnly: true }, meta: { title: '生成与历史', icon: 'clock' } },
    { path: 'reports/daily', redirect: to => ({ name: 'welding-report', query: to.query }) },
    { path: 'reports/:section(parts|jobs|equipment)', redirect: to => {
      const { line, start, end, device_no, project_no } = to.query
      return { name: 'welding-report', params: {}, query: { line, start, end, device_no, project_no } }
    } },
    { path: 'analysis', redirect: to => ({ name: 'welding-report', query: to.query }) },
  ],
}
