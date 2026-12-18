import { defineConfig } from '@playwright/test'

// Drives the production bundle in a real browser against a running engine that holds the
// demonstration data (`recon.cli.seed --story`). Needs RECON_E2E_KEY, an ANALYST key.
// Set RECON_E2E_URL to test a dashboard that is already being served, such as a deployment.
const served = process.env.RECON_E2E_URL

export default defineConfig({
  testDir: './e2e',
  testMatch: '*.e2e.ts',
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  reporter: 'list',
  use: {
    baseURL: served ?? 'http://localhost:4173',
    // The key is typed into the page, so nothing is recorded that could contain it.
    trace: 'off',
    video: 'off',
    screenshot: 'only-on-failure',
    // e.g. "chrome" to use the installed browser instead of Playwright's own download.
    channel: process.env.PLAYWRIGHT_CHANNEL || undefined,
  },
  webServer: served
    ? undefined
    : {
        command: 'npm run preview -- --port 4173 --strictPort',
        url: 'http://localhost:4173',
        reuseExistingServer: false,
      },
})
