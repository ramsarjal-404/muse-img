import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = "http://127.0.0.1:8765";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "../backend/muse/webui", emptyOutDir: true, assetsInlineLimit: 0, target: "chrome120", chunkSizeWarningLimit: 700 },
  server: {
    // The backend only answers its own origin, so the dev proxy presents itself as that.
    proxy: { "/api": { target: backend, changeOrigin: true, headers: { origin: backend, "sec-fetch-site": "same-origin" } } },
  },
});
