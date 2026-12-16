import { onActivated, onBeforeUnmount, onDeactivated, type Ref } from 'vue'

export function useReportLifecycle(active: Ref<boolean>, resume?: () => void, pause?: () => void) {
  onActivated(() => {
    if (active.value) return
    active.value = true
    return resume?.()
  })
  function stop() {
    if (!active.value) return
    active.value = false
    pause?.()
  }
  onDeactivated(stop)
  onBeforeUnmount(stop)
}
