import { defineConfig } from "@playwright/test";
import { AGENT, AGENT_KEY, COPILOT } from "./e2e/fixtures";

const AUTH = "http://127.0.0.1:8004";
const BACKEND = "http://127.0.0.1:8001";
const JUDGE = "http://127.0.0.1:8005";

export default defineConfig({
  testDir: "e2e",
  outputDir: "e2e/test-results",
  reporter: "list",
  workers: 1,
  use: { baseURL: "http://localhost:5174" },
  projects: [
    { name: "sign-in", testMatch: /auth\.setup\.ts/ },
    {
      name: "signed in",
      dependencies: ["sign-in"],
      use: { storageState: "e2e/.auth/dana.json" },
    },
  ],
  webServer: [
    {
      command: "node e2e/stand-ins/auth.mjs",
      url: `${AUTH}/auth/v1/.well-known/jwks.json`,
      reuseExistingServer: false,
    },
    {
      command: "node e2e/stand-ins/judge.mjs",
      url: JUDGE,
      reuseExistingServer: false,
    },
    {
      command: "node e2e/stand-ins/agent.mjs",
      url: `${AGENT}/ping`,
      env: { UNDERCOVER_API: BACKEND, UNDERCOVER_API_KEY: AGENT_KEY },
      reuseExistingServer: false,
    },
    {
      command: "node e2e/stand-ins/copilot.mjs",
      url: `${COPILOT}/ping`,
      env: { UNDERCOVER_API: BACKEND },
      reuseExistingServer: false,
    },
    {
      command:
        "uv run -m backend.seed && uv run -m uvicorn backend.main:app --port 8001",
      url: `${BACKEND}/api/health`,
      env: {
        UNDERCOVER_DB: "e2e/undercover.db",
        UNDERCOVER_AGENT: AGENT,
        UNDERCOVER_AGENT_RUNTIME: "",
        UNDERCOVER_COPILOT: COPILOT,
        UNDERCOVER_COPILOT_RUNTIME: "",
        DATABASE_URL: "",
        MODEL_NAME: "",
        VITE_SUPABASE_URL: AUTH,
        OPENROUTER_URL: JUDGE,
        OPENROUTER_API_KEY: "stand-in",
        UNDERCOVER_API_KEY: AGENT_KEY,
      },
      reuseExistingServer: false,
    },
    {
      command: "npx vite dashboard --port 5174 --strictPort --mode e2e",
      url: "http://localhost:5174",
      env: {
        UNDERCOVER_API: BACKEND,
        VITE_SUPABASE_URL: AUTH,
        VITE_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_stand_in",
      },
      reuseExistingServer: false,
    },
  ],
});
