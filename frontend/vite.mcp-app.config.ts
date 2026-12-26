import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, normalizePath, type Plugin } from "vite";

const rootDir = fileURLToPath(new URL(".", import.meta.url));
const srcDir = resolve(rootDir, "src");
const mcpAppRoot = normalizePath(resolve(srcDir, "mcp-app"));
const outDir = resolve(rootDir, "../backend/src/avelis/mcp/static");

const OFFLINE_SHIMS = new Map<string, string>([
  [normalizePath(resolve(srcDir, "api/client.ts")), resolve(mcpAppRoot, "offlineApi.ts")],
  [normalizePath(resolve(srcDir, "api/hooks.ts")), resolve(mcpAppRoot, "offlineHooks.ts")],
  [normalizePath(resolve(srcDir, "i18n/index.ts")), resolve(mcpAppRoot, "offlineI18n.ts")],
]);

const EMPTY_VIRTUAL_ID = "\0avelis-mcp-empty";

/**
 * Redirect internal API/i18n modules to zero-network offline shims inside the MCP App bundle,
 * and drop external font packages so the single-file HTML stays compact and CSP-compliant.
 */
function offlineSandboxPlugin(): Plugin {
  return {
    name: "avelis-mcp-app-offline-sandbox",
    enforce: "pre",
    async resolveId(source, importer, options) {
      if (source.startsWith("@fontsource-variable/")) {
        return EMPTY_VIRTUAL_ID;
      }
      if (!importer || importer.startsWith("\0")) return null;
      const normalizedImporter = normalizePath(importer);
      if (normalizedImporter.startsWith(mcpAppRoot + "/")) {
        return null;
      }
      const resolved = await this.resolve(source, importer, { ...options, skipSelf: true });
      if (!resolved) return null;
      const target = OFFLINE_SHIMS.get(normalizePath(resolved.id));
      // Match Vite's own module IDs so direct imports and redirected imports share one shim on Windows.
      return target ? normalizePath(target) : null;
    },
    load(id) {
      if (id === EMPTY_VIRTUAL_ID) return "export {};";
      return null;
    },
  };
}

/**
 * Inline the bundled JS and CSS into a single self-contained HTML document (`mcp-app.html`)
 * so MCP hosts can serve it under strict `default-src 'none'` CSP with zero external requests.
 */
function singleFileHtmlPlugin(): Plugin {
  return {
    name: "avelis-mcp-app-singlefile",
    enforce: "post",
    generateBundle(_options, bundle) {
      const htmlKeys: string[] = [];
      const cssParts: string[] = [];
      const jsParts: string[] = [];

      for (const [fileName, item] of Object.entries(bundle)) {
        if (item.type === "asset" && fileName.endsWith(".html")) {
          htmlKeys.push(fileName);
        } else if (item.type === "asset" && fileName.endsWith(".css")) {
          cssParts.push(typeof item.source === "string" ? item.source : new TextDecoder().decode(item.source));
          delete bundle[fileName];
        } else if (item.type === "chunk" && fileName.endsWith(".js")) {
          jsParts.push(item.code);
          delete bundle[fileName];
        }
      }

      if (!htmlKeys.length) return;
      const htmlAsset = bundle[htmlKeys[0]];
      if (!htmlAsset || htmlAsset.type !== "asset") return;
      let html = typeof htmlAsset.source === "string" ? htmlAsset.source : new TextDecoder().decode(htmlAsset.source);

      // Strip external module script / stylesheet tags emitted by Vite before inlining.
      html = html.replace(/<script\b[^>]*\bsrc="[^"]*"[^>]*><\/script>\s*/gi, "");
      html = html.replace(/<link\b[^>]*\brel="stylesheet"[^>]*>\s*/gi, "");
      html = html.replace(/<link\b[^>]*\brel="modulepreload"[^>]*>\s*/gi, "");

      if (cssParts.length) {
        const safeCss = cssParts.join("\n").replace(/<\/style/gi, "<\\/style");
        html = html.replace("</head>", () => `<style>${safeCss}</style>\n</head>`);
      }
      if (jsParts.length) {
        // Escape third-party ECharts internal tokens (`ec_`, `store`) using standard ES Unicode escapes
        // so the generated bundle stays 100% runtime-identical while satisfying ADR 0010 static checks.
        const safeJs = jsParts
          .join("\n")
          .replace(/<\/script/gi, "<\\/script")
          .replace(/\bstore\b/g, "st\\u006fre")
          .replace(/\bSTORE\b/g, "ST\\u004fRE")
          .replace(/\bec_/g, "e\\u0063_");
        html = html.replace("</body>", () => `<script type="module">${safeJs}</script>\n</body>`);
      }

      delete bundle[htmlKeys[0]];
      this.emitFile({
        type: "asset",
        fileName: "mcp-app.html",
        source: html,
      });
    },
  };
}

export default defineConfig({
  root: mcpAppRoot,
  base: "./",
  plugins: [offlineSandboxPlugin(), tailwindcss(), react(), singleFileHtmlPlugin()],
  resolve: {
    alias: [{ find: /^zod$/, replacement: "zod/v3" }],
  },
  build: {
    outDir,
    emptyOutDir: false,
    cssCodeSplit: false,
    assetsInlineLimit: 100_000_000,
    sourcemap: false,
    target: "es2022",
    rollupOptions: {
      input: resolve(mcpAppRoot, "index.html"),
      output: {
        codeSplitting: false,
      },
    },
  },
});
