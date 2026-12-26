import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 前端通过 /api 访问后端；MCP 与 OAuth 端点（/mcp、/oauth、/.well-known）也代理过去，开发时外部客户端可以连 5173。
// 生产环境由后端单端口同时提供，不经过 Vite。
// Tailwind v4 经 @tailwindcss/vite 接入；入口与层序见 src/styles/index.css（不启用 Preflight）。
export default defineConfig({
  plugins: [tailwindcss(), react()],
  // A2UI 0.17 inspects Zod 3 schema internals. Match only bare imports, never zod/v4.
  resolve: { alias: [{ find: /^zod$/, replacement: "zod/v3" }] },
  build: {
    rolldownOptions: {
      output: {
        codeSplitting: {
          // 将通用控件依赖和图表底层库分别缓存，图表仍由 EChart 入口按需加载。
          groups: [
            { name: "react", test: /\/node_modules\/(react|react-dom|react-router|scheduler)\// },
            { name: "motion", test: /\/node_modules\/(motion|framer-motion|motion-dom|motion-utils)\// },
            { name: "zrender", test: /\/node_modules\/zrender\// },
            { name: "echarts-core", test: /\/node_modules\/echarts\/lib\/(core|coord|data|model|scale)\// },
          ],
        },
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: Object.fromEntries(["/api", "/mcp", "/oauth/authorize", "/oauth/token", "/oauth/revoke", "/oauth/register", "/.well-known"].map((path) =>
      [path, { target: process.env.AVELIS_API ?? "http://127.0.0.1:8000", changeOrigin: false }])),
  },
});
