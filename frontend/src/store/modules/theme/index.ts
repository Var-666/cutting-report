import { computed, ref, watch } from 'vue'
import { usePreferredDark } from '@vueuse/core'
import { defineStore } from 'pinia'
import { localStg } from '@/utils/storage'

export const useThemeStore = defineStore('theme-store', () => {
  const systemDark = usePreferredDark()
  const previous = localStg.get('themeSettings')
  const mode = ref(localStg.get('colorMode') ?? previous?.themeScheme ?? (localStg.get('darkMode') ? 'dark' : 'light'))
  const darkMode = computed(() => mode.value === 'auto' ? systemDark.value : mode.value === 'dark')
  watch(darkMode, dark => {
    document.documentElement.classList.toggle('dark', dark)
    localStg.set('darkMode', dark)
  }, { immediate: true })
  watch(mode, value => localStg.set('colorMode', value))
  return { mode, darkMode }
})
