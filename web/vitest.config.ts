import { fileURLToPath } from "node:url";
import { configDefaults, defineConfig } from "vitest/config";

export default defineConfig({
  // The same `@/` alias as tsconfig.json, for the component tests.
  resolve: { alias: { "@": fileURLToPath(new URL(".", import.meta.url)) } },
  test: {
    // The end-to-end tests are Playwright's (`npm run e2e`), not Vitest's.
    exclude: [...configDefaults.exclude, "e2e/**"],
  },
});
