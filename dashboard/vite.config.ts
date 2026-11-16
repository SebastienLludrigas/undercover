import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/** `npm run dev` reads the Supabase settings from the repo root's .env; the tests
 * set their own. */
export default defineConfig(({ mode }) => ({
  plugins: [react()],
  envDir: mode === "development" ? ".." : undefined,
  server: {
    proxy: { "/api": process.env.UNDERCOVER_API ?? "http://127.0.0.1:8000" },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["src/setup.ts"],
    env: {
      VITE_SUPABASE_URL: "http://supabase.test",
      VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_test",
    },
    coverage: {
      include: ["src/**"],
      exclude: ["src/main.tsx"],
      thresholds: { statements: 80 },
    },
  },
}));
