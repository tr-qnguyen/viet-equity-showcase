import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser only talks to /api; Vite forwards it to the read-only FastAPI server, so no CORS setup is needed in development.
export default defineConfig(({ mode }) => ({
  // `vite build --mode demo` = the online demo on GitHub Pages: served under /<repository>/, reads recorded API answers
  // (scripts/record_static_demo.py) instead of the Python API.
  base: mode === "demo" ? "/viet-equity-showcase/" : "/",
  define: { "import.meta.env.VITE_STATIC": JSON.stringify(mode === "demo" ? "1" : "") },
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  // Closed beta: `vite preview` serves the built app on one port and forwards only /api (read-only) to FastAPI; a tunnel hostname is allowed.
  preview: { proxy: { "/api": "http://127.0.0.1:8000" }, allowedHosts: true },
}));
