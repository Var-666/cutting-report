import type { SoybeanComponents } from '@/vendor/soybean-admin/components'

declare module 'vue' {
  interface GlobalComponents extends SoybeanComponents {
    AppSelect: typeof import('@/components/common/AppSelect.vue')['default']
  }
}
