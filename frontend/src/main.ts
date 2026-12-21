import { VueQueryPlugin } from '@tanstack/vue-query'
import { queryClient } from './api/queryClient'
import { createApp } from 'vue'
import { loadRouteLocation } from 'vue-router'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './assets/application.css'

const app = createApp(App)
const pinia = createPinia()
// Login and session recovery do not need the authenticated workspace controls.
const unregister = router.beforeEach(async to => {
  if (to.meta.public) return
  const [{ setupI18n }, { default: AppSelect }] = await Promise.all([
    import('./locales'),
    import('@/components/common/AppSelect.vue'),
    import('./layouts/WorkspaceProviders.vue'),
    loadRouteLocation(to),
  ])
  setupI18n(app)
  app.component('AppSelect', AppSelect)
  unregister()
})
app
  .use(pinia)
  .use(VueQueryPlugin, { queryClient })
  .use(router)
  .mount('#app')
