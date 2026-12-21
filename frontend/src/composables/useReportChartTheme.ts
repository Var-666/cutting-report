import { computed, watch } from 'vue'
import { useChartPalette } from '@/theme/reportVariables'
import { useThemeStore } from '../store/modules/theme'

export function useReportChartTheme(redraw: () => void) {
  const theme = useThemeStore()
  const vars = useChartPalette()
  const darkMode = computed(() => theme.darkMode)
  const colors = computed(() => ({ primary: vars.value.primaryColor, secondary: vars.value.successColor, accent: vars.value.warningColor }))
  watch([darkMode, vars], redraw, { flush: 'post' })
  return { darkMode, colors, vars }
}
