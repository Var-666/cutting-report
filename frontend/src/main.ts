import { VueQueryPlugin } from '@tanstack/vue-query'
import { queryClient } from './api/queryClient'
import { createApp } from 'vue'
import { loadRouteLocation } from 'vue-router'
import { createPinia } from 'pinia'
import App from './App.vue'
import { observeBrowserErrors } from './api/browserObservations'
import router from './router'
import 'virtual:uno.css'
import './assets/application.css'
import { resetSetupStore } from './store/plugins/index.ts'

const app = createApp(App)
const observations = observeBrowserErrors()
const previousErrorHandler = app.config.errorHandler
app.config.errorHandler = (error, instance, info) => {
  observations.vue()
  if (previousErrorHandler) previousErrorHandler(error, instance, info)
  else console.error(error)
}
if (import.meta.hot) import.meta.hot.dispose(observations.stop)
const pinia = createPinia()
pinia.use(resetSetupStore)
// Login and session recovery do not need the authenticated workspace controls.
const unregister = router.beforeEach(async to => {
  if (to.meta.public) return
  const [{ setupI18n }, { setupSoybeanComponents }, { default: AppSelect }] = await Promise.all([
    import('./locales'),
    import('./vendor/soybean-admin/components'),
    import('@/components/common/AppSelect.vue'),
    import('./layouts/WorkspaceProviders.vue'),
    loadRouteLocation(to),
  ])
  setupI18n(app)
  app.component('AppSelect', AppSelect)
  setupSoybeanComponents(app)
  unregister()
})
app
  .use(pinia)
  .use(VueQueryPlugin, { queryClient })
  .use(router)
  .mount('#app')
