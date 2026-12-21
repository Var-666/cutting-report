import type { LocationQueryRaw, RouteRecordName } from 'vue-router'

const switchQueries = new Map<RouteRecordName | null | undefined, () => LocationQueryRaw>()

export function registerDeviceSwitchQuery(routeName: RouteRecordName | null | undefined, reader: () => LocationQueryRaw) {
  switchQueries.set(routeName, reader)
  return () => { if (switchQueries.get(routeName) === reader) switchQueries.delete(routeName) }
}
export function deviceSwitchQuery(routeName: RouteRecordName | null | undefined) { return switchQueries.get(routeName)?.() }

const switchGuards = new Map<RouteRecordName | null | undefined, () => boolean | Promise<boolean>>()
export function registerDeviceSwitchGuard(routeName: RouteRecordName | null | undefined, guard: () => boolean | Promise<boolean>) {
  switchGuards.set(routeName, guard)
  return () => { if (switchGuards.get(routeName) === guard) switchGuards.delete(routeName) }
}
export async function allowDeviceSwitch(routeName: RouteRecordName | null | undefined) { return await switchGuards.get(routeName)?.() ?? true }

export function resetDeviceSwitches() {
  switchQueries.clear()
  switchGuards.clear()
}
