import { firstPage } from '../state/access'
import { session } from '../state/session'
import { reportAsyncError } from '../api/browserObservations.ts'
import { lineHome, routeLineType, selectedLineType } from '../utils/productionLines.ts'
import { navigationSection } from '../router/menus.ts'
import { onMounted, ref } from 'vue'
import { isNavigationFailure, NavigationFailureType, useRoute, useRouter } from 'vue-router'
import { allowDeviceSwitch, deviceSwitchQuery } from '../router/deviceSwitch'
import { changeDevice, deviceSelection, loadDevices } from '../state/devices.ts'

export function useDeviceSelection() {
  const route = useRoute()
  const router = useRouter()
  const switching = ref(false)
  async function switchDevice(id: string, enter = false) {
    if (switching.value || (id === deviceSelection.id && (!enter || route.name === 'welding-report'))) return
    switching.value = true
    try {
      const previous = deviceSelection.id
      const sameType = selectedLineType(deviceSelection.items, id) === selectedLineType(deviceSelection.items, previous)
      const query = sameType && navigationSection(route.path) === 'line' ? deviceSwitchQuery(route.name) : null
      const goHome = !sameType || (enter && (id === previous || !query))
      if (!goHome && routeLineType(route)) {
        await router.replace({ query: { ...route.query, ...query, line: id } })
        return
      }
      if (!await allowDeviceSwitch(route.name)) return
      if (goHome) {
        const page = session.user?.role === 'member' ? firstPage(session.user, selectedLineType(deviceSelection.items, id)) : undefined
        if (session.user?.role === 'member' && !page) return
        const home = router.resolve(page ? { name: page } : lineHome(deviceSelection.items, id))
        if (routeLineType(home)) await router.replace({ path: home.path, query: { ...home.query, line: id }, hash: home.hash })
        else if (!await router.replace(home.fullPath)) changeDevice(id)
        return
      }
      if (query) {
        const failure = await router.replace({ query: { ...route.query, ...query } })
        if (failure && !isNavigationFailure(failure, NavigationFailureType.duplicated)) return
      }
      changeDevice(id)
    } finally { switching.value = false }
  }
  onMounted(() => { if (!deviceSelection.error) loadDevices().catch(reportAsyncError) })
  return { deviceSelection, switching, switchDevice, enterLine: (id: string) => switchDevice(id, true), loadDevices }
}
