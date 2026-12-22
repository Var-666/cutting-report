import type { User } from '../types/auth'
import type { AdminMenu } from '../router/menus'

export function allowed(user: User | null, key: string) {
  if (!user) return false
  if (user.role === 'worker') return key === 'worker-tasks'
  if (key === 'worker-tasks') return false
  if (user.role === 'admin') return true
  return pages.includes(key) && user.access?.permissions.includes(key) === true
}

// Keep the landing page independent of permission checkbox ordering.
const pages = [
  'admin-home', 'cutting-home', 'leadership-report', 'workshop-report', 'equipment-report',
  'cutting-dispatch', 'welding-report', 'profile-cutting-report', 'alarm-center',
  'pdm-statistics', 'automation', 'model-usage',
]

const byLine: Record<string, string[]> = {
  cutting: ['cutting-home', 'leadership-report', 'workshop-report', 'equipment-report', 'cutting-dispatch'],
  welding: ['welding-report'],
  profile_cutting: ['profile-cutting-report'],
}

export function firstPage(user: User, lineType?: string) {
  return (lineType ? byLine[lineType] ?? [] : pages).find(key => allowed(user, key))
}

export function authorizedMenus(items: AdminMenu[], user: User | null): AdminMenu[] {
  if (user?.role === 'admin') return items
  const menus: AdminMenu[] = []
  for (const item of items) {
    if (!item.children) {
      if (allowed(user, String(item.routeName ?? item.key))) menus.push(item)
      continue
    }
    const children = authorizedMenus(item.children, user)
    if (children.length) menus.push({ ...item, children })
  }
  return menus
}
