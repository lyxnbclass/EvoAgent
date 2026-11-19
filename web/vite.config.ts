import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

type ProcessGlobal = typeof globalThis & {
  process?: { env?: Record<string, string | undefined> };
};

const apiProxy = (globalThis as ProcessGlobal).process?.env?.EVOAGENT_API_PROXY;

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api/v1": {
        target: apiProxy ?? "http://127.0.0.1:8000",
        changeOrigin: false,
      },
    },
  },
});
