import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Local runs point the dev and preview proxy at a backend on another port with P24_API_URL.
const apiTarget = process.env.P24_API_URL || "http://127.0.0.1:8224";

const proxy = Object.fromEntries(
  ["/api", "/health", "/openapi.json", "/docs", "/metrics", "/redoc"].map((path) => [path, apiTarget]),
);

export default defineConfig({
  plugins: [react()],
  server: { proxy },
  preview: { host: "127.0.0.1", port: 5224, strictPort: true, proxy },
});
