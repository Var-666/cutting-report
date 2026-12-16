import { reactive } from 'vue'
import { queryClient } from '../api/queryClient'

export const reportPreload = reactive({ identity: '', items: [] as { key: string; label: string; status: string }[] })
export let generation = 0

export function stopReportPreload() {
  generation += 1
  queryClient.clear()
  reportPreload.identity = ''
  reportPreload.items = []
}
