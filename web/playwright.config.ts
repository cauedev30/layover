import { defineConfig, devices } from "@playwright/test";

// With `E2E_BASE_URL` the tests visit a page that is already served (CI: the `web` container). Without it,
// the config builds the static site and serves `out/` on port 3000. Either way the API must already be
// running: the tests walk the real thing, and they share one database, so they run one at a time.
const baseURL = process.env.E2E_BASE_URL ?? "http://localhost:3000";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  // The central story waits for a few polls (3 s and 5 s) on a database that may be far away.
  timeout: 60_000,
  expect: { timeout: 15_000 },
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL,
    trace: "retain-on-failure",
  },
  projects: [
    // The stories. The README pictures are a separate project, retaken by hand with `npm run screenshots`.
    { name: "default", testIgnore: "screenshots.spec.ts", use: { ...devices["Desktop Chrome"] } },
    { name: "screenshots", testMatch: "screenshots.spec.ts", use: { ...devices["Desktop Chrome"] } },
  ],
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: "npm run build && npx serve out --listen 3000 --no-clipboard",
        url: baseURL,
        reuseExistingServer: true,
        timeout: 240_000,
      },
});
