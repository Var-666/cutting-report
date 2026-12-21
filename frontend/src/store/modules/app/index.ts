import { defineStore } from 'pinia'
import { usePreferredReducedMotion } from '@vueuse/core'
import { computed } from 'vue'

export const useAppStore = defineStore('app', () => {
  const motion = usePreferredReducedMotion()
  return { reducedMotion: computed(() => motion.value === 'reduce') }
})
