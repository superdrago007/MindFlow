import react from "@vitejs/plugin-react";
import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, process.cwd(), "VITE_");
  const apiBaseUrl = env.VITE_API_BASE_URL?.trim();

  if (command === "build") {
    if (!apiBaseUrl) {
      throw new Error(
        "VITE_API_BASE_URL is required for a production build. Set it to the deployed backend origin, such as https://mindflow-api.onrender.com."
      );
    }

    let backendUrl: URL;
    try {
      backendUrl = new URL(apiBaseUrl);
    } catch {
      throw new Error(
        "VITE_API_BASE_URL must be the absolute HTTPS origin of the backend, without an API path."
      );
    }

    if (
      backendUrl.protocol !== "https:" ||
      !backendUrl.hostname ||
      backendUrl.pathname !== "/" ||
      backendUrl.search ||
      backendUrl.hash ||
      backendUrl.username ||
      backendUrl.password
    ) {
      throw new Error(
        "VITE_API_BASE_URL must be the absolute HTTPS origin of the backend, without an API path."
      );
    }
  }

  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": {
          target: "http://127.0.0.1:8000",
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, "")
        }
      }
    },
    test: {
      environment: "jsdom",
      setupFiles: "./src/test/setup.ts",
      globals: true,
      css: true
    }
  };
});
