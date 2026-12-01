import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

/** `npm run dev` and `npm run build` read the Supabase settings from the repo
 * root's .env, or from the environment without one; the tests set their own. A
 * build puts React, the Supabase client and the Copilot's markdown in chunks of
 * their own. */
export default defineConfig(({ command, mode }) => ({
  plugins: [react()],
  envDir: command === "build" || mode === "development" ? ".." : undefined,
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: "react",
              test: /node_modules[\\/](react|react-dom|scheduler)[\\/]/,
            },
            { name: "supabase", test: /node_modules[\\/]@supabase[\\/]/ },
            {
              name: "markdown",
              test: /node_modules[\\/](react-markdown|remark-gfm)[\\/]/,
            },
          ],
        },
      },
    },
  },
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
