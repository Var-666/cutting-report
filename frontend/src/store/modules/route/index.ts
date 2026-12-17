import type { RouteRecordName } from 'vue-router'
import type { AdminMenu } from '../../../router/menus'
import { computed, h } from 'vue'
import { defineStore } from 'pinia'
import router from '../../../router'
import { adminMenus, navigationSection } from '../../../router/menus.ts'
import AppIcon from '@/components/common/AppIcon.vue'
import { deviceSelection } from '../../../state/devices.ts'
import { lineHome, productionGroups, productionLineIcon, routeLineType, selectedLineType } from '../../../utils/productionLines.ts'

export const useRouteStore = defineStore('theme-route-adapter', () => {
  const menus = computed(() => {
    function convert(items: AdminMenu[]): App.Global.Menu[] {
      return items.map(item => ({
        ...item,
        key: String(item.key),
        routeKey: String(item.key),
        routePath: router.resolve(item.routeName ? { name: item.routeName } : item.children ? String(item.key) : { name: item.key }).path,
        onClick: item.routeName ? () => router.push({ name: item.routeName }) : undefined,
        icon: () => h(AppIcon, { name: item.icon || '', size: 20, tone: 'current' }),
        children: item.children ? convert(item.children) : undefined,
      }))
    }
    return convert(adminMenus(router.options.routes.find(item => item.path === '/admin')?.children || [], '/admin', selectedLineType(deviceSelection.items, deviceSelection.id)))
  })
  const section = computed(() => navigationSection(router.currentRoute.value.path))
  const sharedKeys = new Set(['admin-home', 'automation', 'alarm-center', 'pdm-statistics', '/admin/settings', '/admin/operations'])
  const sharedMenus = computed(() => menus.value.filter(menu => sharedKeys.has(menu.key)))
  const lineMenus = computed(() => menus.value.filter(menu => !sharedKeys.has(menu.key)))
  const settingsMenu = computed(() => sharedMenus.value.find(menu => menu.key === '/admin/settings'))
  const operationsMenu = computed(() => sharedMenus.value.find(menu => menu.key === '/admin/operations'))
  const activeLine = computed(() => deviceSelection.items.find(item => item.id === deviceSelection.id))
  const secondaryMenus = computed(() => {
    if (section.value === 'settings') return settingsMenu.value?.children || []
    if (section.value === 'operations') return operationsMenu.value?.children || []
    return section.value === 'line' && selectedLineType(deviceSelection.items, deviceSelection.id) === 'cutting' ? lineMenus.value : []
  })
  const primaryKey = computed(() => {
    if (section.value === 'line') return `line:${deviceSelection.id}`
    if (section.value === 'settings') return '/admin/settings'
    if (section.value === 'operations') return '/admin/operations'
    return String(router.currentRoute.value.name)
  })
  function lineGroups(expandCurrent: boolean): App.Global.Menu[] {
    return productionGroups(deviceSelection.items).flatMap(group => {
      const icon = () => h(AppIcon, { name: productionLineIcon(group.id), size: 20, tone: 'current' })
      const children = group.items.map(line => ({
        key: `line:${line.id}`, routeKey: `line:${line.id}`, routePath: lineHome(deviceSelection.items, line.id), label: line.name,
        icon,
        ...(expandCurrent && section.value === 'line' && line.id === deviceSelection.id && secondaryMenus.value.length ? {
          children: secondaryMenus.value,
          onClick: () => router.push(lineHome(deviceSelection.items, line.id)),
        } : {}),
      }))
      if (group.id === 'profile_cutting') return children
      return [{ key: `type:${group.id}`, routeKey: `type:${group.id}`, routePath: '', label: group.name, icon, children }]
    })
  }
  function primaryNavigation(expandCurrent: boolean) {
    return [
      ...sharedMenus.value.filter(menu => menu.key === 'admin-home' || menu.key === 'automation' || menu.key === 'alarm-center'),
      ...lineGroups(expandCurrent),
      ...sharedMenus.value.filter(menu => menu.key === 'pdm-statistics'),
      ...(operationsMenu.value ? [expandCurrent ? operationsMenu.value : { ...operationsMenu.value, children: undefined }] : []),
    ]
  }
  const primaryMenus = computed(() => primaryNavigation(false))
  const navigationMenus = computed(() => [...primaryNavigation(true), ...(settingsMenu.value ? [settingsMenu.value] : [])])
  function getSelectedMenuKeyPath(key: RouteRecordName, items = menus.value, parents: string[] = []): string[] {
    for (const item of items) {
      const path = [...parents, item.key]
      if (item.key === key || item.routeName === key) return path
      const found = item.children && getSelectedMenuKeyPath(key, item.children, path)
      if (found?.length) return found
    }
    return []
  }
  function findMenu(key: RouteRecordName, items = menus.value): App.Global.Menu | undefined {
    for (const item of items) {
      if (item.key === key || item.routeName === key) return item
      const child = item.children && findMenu(key, item.children)
      if (child) return child
    }
  }
  const searchMenus = computed(() => {
    const flat = (items: App.Global.Menu[]): App.Global.Menu[] => items.flatMap(item => item.children ? [ ...(item.routeName ? [item] : []), ...flat(item.children)] : [item])
    const active = activeLine.value
    const pages = flat(menus.value).map(menu => {
      const target = router.resolve(menu.routePath)
      if (!active || !routeLineType(target)) return menu
      return { ...menu, routePath: router.resolve({ path: target.path, query: { line: active.id } }).fullPath, label: `${menu.label} · ${active.name}` }
    })
    const paths = new Set(pages.map(menu => menu.routePath))
    for (const line of deviceSelection.items) {
      if (!line.enabled) continue
      const target = router.resolve(lineHome(deviceSelection.items, line.id))
      const path = router.resolve({ path: target.path, query: { ...target.query, line: line.id } }).fullPath
      if (paths.has(path)) continue
      const title = target.meta.title
      pages.push({
        key: `line:${line.id}`, routeKey: `line:${line.id}`, routePath: path,
        label: title && title !== line.name ? `${line.name} · ${title}` : line.name,
        icon: () => h(AppIcon, { name: productionLineIcon(line.type), size: 20, tone: 'current' }),
      })
      paths.add(path)
    }
    return pages
  })
  return { menus, searchMenus, getSelectedMenuKeyPath, findMenu, section, primaryKey, primaryMenus, navigationMenus, secondaryMenus, settingsMenu, activeLine }
})
