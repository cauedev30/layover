import { configDefaults, defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    // The end-to-end tests are Playwright's (`npm run e2e`), not Vitest's.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
