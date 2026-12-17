import { createSSRApp, h } from 'vue'
import { renderToString } from '@vue/server-renderer'
import { setup as setupCssr } from '@css-render/vue3-ssr'

export async function renderComponent(component, props = {}, slots = {}) {
  const app = createSSRApp({ render: () => h(component, props, slots) })
  setupCssr(app)
  return renderToString(app)
}
