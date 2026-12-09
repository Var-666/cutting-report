import { defineConfig, mergeConfig } from 'vitest/config'
import viteConfig from './vite.config'

export default mergeConfig(viteConfig, defineConfig({
  test: {
    include: ['tests/*.spec.ts', 'tests/components/**/*.spec.ts'],
    restoreMocks: true,
    unstubGlobals: true,
  },
}))
