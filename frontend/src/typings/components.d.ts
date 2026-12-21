import 'vue'

declare module 'vue' {
  interface GlobalComponents {
    AppSelect: typeof import('@/components/common/AppSelect.vue')['default']
  }
}
