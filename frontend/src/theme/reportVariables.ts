import { computed } from 'vue'
import { useThemeStore } from '@/store/modules/theme'

export const uiFontFamily = 'ui-sans-serif, system-ui, "PingFang SC", "Microsoft YaHei", sans-serif'
export const chartLabelSize = 12

// Canvas gradients need concrete sRGB values, including when CSS uses OKLCH.
export function useChartPalette() {
  const theme = useThemeStore()
  return computed(() => {
    const dark = theme.darkMode
    return {
      fontFamily: uiFontFamily,
      textColor1: dark ? '#f0f1f3' : '#202228',
      textColor2: dark ? '#cbced5' : '#464b55',
      textColor3: dark ? '#a4a8b1' : '#656b76',
      borderColor: dark ? '#35373c' : '#e5e7eb',
      dividerColor: dark ? '#35373c' : '#e5e7eb',
      popoverColor: dark ? '#27282c' : '#fff',
      cardColor: dark ? '#202124' : '#fff',
      primaryColor: dark ? '#9bb7ff' : '#385bd4',
      lengthColor: dark ? '#53cabb' : '#168e89',
      durationColor: dark ? '#b6a2fa' : '#8165d6',
      infoColor: dark ? '#82abff' : '#4072d9',
      successColor: dark ? '#53c997' : '#188963',
      warningColor: dark ? '#f5b962' : '#e59a38',
      errorColor: dark ? '#f87171' : '#dc2626',
    }
  })
}

export type ChartPalette = ReturnType<typeof useChartPalette>['value']
