import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

// The API is proxied under /api so the browser talks to one origin (no CORS, SSE-friendly).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    rollupOptions: {
      output: {
        // Libraries change less often than the app: separate chunks stay cached across releases.
        manualChunks(id: string) {
          if (!id.includes("node_modules")) return undefined;
          if (/[\\/]node_modules[\\/](react|react-dom|scheduler)[\\/]/.test(id)) return "react";
          if (/[\\/]node_modules[\\/](react-markdown|remark-|rehype-|micromark|mdast-|hast-|unified|unist-|vfile|property-information|space-separated|comma-separated|decode-named|character-|html-url|trim-lines|devlop|bail|ccount|is-plain-obj|trough|zwitch|longest-streak|markdown-table|escape-string|estree-util|style-to)/.test(id)) return "markdown";
          if (/[\\/]node_modules[\\/](@radix-ui|cmdk|@floating-ui)[\\/]/.test(id)) return "ui";
          return undefined;
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.NEXUS_API_URL ?? "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
