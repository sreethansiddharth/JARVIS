/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// Dev: `npm run dev` proxies API + WebSocket to the backend on 127.0.0.1:5000.
// Prod: `npm run build` -> dist/, served by the backend itself.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Fonts ship as real files: the server's Content-Security-Policy (default-src 'self') blocks data: URIs.
  build: { assetsInlineLimit: (file: string) => (/\.(woff2?|ttf|otf)$/.test(file) ? false : undefined) },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://127.0.0.1:5000",
      "/ws": { target: "ws://127.0.0.1:5000", ws: true },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./tests/setup.ts"],
    include: ["tests/**/*.test.{ts,tsx}"],
    globals: true,
    testTimeout: 15000, // jsdom UI flows can exceed 5 s when all files run in parallel
  },
});
