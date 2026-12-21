import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import tailwindcss from '@tailwindcss/vite'
import { fileURLToPath, URL } from 'node:url'
import { compilerOptions } from './tsconfig.json'

export default defineConfig({
  plugins: [tailwindcss(), vue()],
  define: { BUILD_TIME: JSON.stringify(new Date().toISOString()) },
  resolve: {
    alias: Object.fromEntries(Object.entries(compilerOptions.paths).map(([key, [path]]) => [
      key.replace(/\/\*$/, ''),
      fileURLToPath(new URL(path.replace(/\/\*$/, ''), import.meta.url)),
    ])),
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/reports': 'http://127.0.0.1:8000',
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/\/src\/(?:api\/reportDates|utils\/dateDisplay|composables\/useReportLifecycle)\.ts$/.test(id)) return 'report-common'
          if (/\/node_modules\/(?:@vue\/(?:runtime-core|runtime-dom|reactivity|shared)|vue|vue-router|pinia)\//.test(id)) return 'vue-runtime'
        },
      },
    },
  },
})

