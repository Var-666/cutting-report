import { defineConfig } from '@playwright/test'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const port = Number(process.env.TEST_BROWSER_PORT ?? '4177')
const baseURL = `http://127.0.0.1:${port}`

export default defineConfig({
  testDir: './tests/e2e',
  workers: 1,
  timeout: 45_000,
  reporter: 'list',
  use: { baseURL, browserName: 'chromium', viewport: { width: 1440, height: 900 }, trace: 'retain-on-failure' },
  webServer: {
    cwd: root,
    env: { TEST_PYTHON: process.env.TEST_PYTHON || resolve(root, '.venv/bin/python'), PYTHONPATH: 'backend' },
    command: `"$TEST_PYTHON" -m tests.e2e_server ${port}`,
    url: `${baseURL}/api/v1/auth/status`,
    timeout: 180_000,
    gracefulShutdown: { signal: 'SIGTERM', timeout: 10_000 },
    reuseExistingServer: false,
  },
})
