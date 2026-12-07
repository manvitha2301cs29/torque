import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // The main bundle is ~220 kB. The only bigger chunk is the vis-timeline library (~700 kB), which is one
  // module (can't be split further) and loads lazily after the first screen, so the limit is set just above it.
  build: { chunkSizeWarningLimit: 750 },
  server: {
    port: 5173,
    proxy: {
      "/api": "http://localhost:8000",
      "/ws": { target: "ws://localhost:8000", ws: true },
    },
  },
});
