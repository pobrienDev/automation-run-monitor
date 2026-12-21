import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: { "/api": "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    // Away from UTC, so that a time shown in local time fails the tests.
    env: { TZ: "America/New_York" },
    setupFiles: "src/test/setup.ts",
  },
});
