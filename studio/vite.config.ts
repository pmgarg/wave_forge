import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The build output (dist/) is committed so that `wf studio` works without npm.
// File names are stable (no content hash) to keep the committed diff small; the
// service answers with Cache-Control: no-cache, so stale assets are not an issue.
export default defineConfig({
  plugins: [react()],
  base: "./",
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        entryFileNames: "assets/studio.js",
        chunkFileNames: "assets/[name].js",
        assetFileNames: "assets/studio[extname]",
      },
    },
  },
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:8765" },
  },
});
