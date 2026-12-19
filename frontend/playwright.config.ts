import { defineConfig } from '@playwright/test'
export default defineConfig({
  testDir:'./tests',
  testMatch:'*.spec.ts',
  workers:1,
  timeout:45_000,
  use: {
    baseURL: process.env.TRACEOS_UI_URL || 'http://127.0.0.1:5173',
    browserName:'chromium',
    launchOptions: process.env.TRACEOS_CHROME ? { executablePath:process.env.TRACEOS_CHROME, args:['--no-sandbox'] } : {},
    viewport:{width:1366,height:768},
    trace:'retain-on-failure',
  },
})
