import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// En desarrollo, /api va al BFF local (uv run claims-bff, puerto 8300). En build, el BFF sirve web/dist.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": "http://127.0.0.1:8300" } },
});
