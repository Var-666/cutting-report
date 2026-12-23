import type { ProductionLine } from '../types/devices'
import type { RouteLocationNormalized } from 'vue-router'

const lineTypes: Partial<Record<string, { name: string; home: string; icon: string }>> = {
  cutting: { name: '切割', home: '/admin/cutting/home', icon: 'laser-cutter' },
  welding: { name: '焊接', home: '/admin/welding/reports', icon: 'welding-torch' },
  profile_cutting: { name: '型材切割', home: '/admin/profile-cutting/reports', icon: 'profile-cutter' },
}

export function canReadLine(line?: Pick<ProductionLine, 'enabled' | 'source_configured'>) {
  return !!line?.enabled && line.source_configured !== false
}

export function productionLineIcon(type: string) {
  return lineTypes[type]?.icon || 'factory'
}

export function productionGroups(items: ProductionLine[]) {
  const groups = new Map<string, { id: string; name: string; items: ProductionLine[] }>()
  for (const item of items) {
    const type = item.type
    if (!groups.has(type)) groups.set(type, { id: type, name: item.type_name || lineTypes[type]?.name || type, items: [] })
    groups.get(type)!.items.push(item)
  }
  return [...groups.values()]
}

export function selectedLineType(items: ProductionLine[], id: string) {
  return items.find(item => item.id === id)?.type || 'cutting'
}

export function lineHome(items: ProductionLine[], id: string) {
  const line = items.find(item => item.id === id)
  return line?.home_path || lineTypes[selectedLineType(items, id)]?.home || '/admin/home'
}

export function routeLineType({ meta }: { name: RouteLocationNormalized['name'] | null; meta: RouteLocationNormalized['meta'] }) {
  return meta.line
}
