import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";
import { readFileSync } from "fs";

/**
 * The bundled fonts' licence texts travel with the build (dist/licenses/), beside the font files
 * Vite emits into dist/assets: the web build, the desktop bundle and the demo image all ship
 * dist/. The manifest is src/assets/fonts/fonts.json (recorded in the release notices).
 */
function bundledFontLicences() {
  const fontsDir = path.resolve(__dirname, "src/assets/fonts");
  return {
    name: "eurogas-bundled-font-licences",
    generateBundle(this: { emitFile: (file: { type: "asset"; fileName: string; source: string }) => void }) {
      const manifest = JSON.parse(readFileSync(path.join(fontsDir, "fonts.json"), "utf8")) as {
        fonts: { name: string; license: string; license_file: string }[];
      };
      for (const font of manifest.fonts) {
        this.emitFile({
          type: "asset",
          fileName: `licenses/${font.name}-${font.license}.txt`,
          source: readFileSync(path.join(fontsDir, font.license_file), "utf8"),
        });
      }
    },
  };
}

const CASCADE_LAYER_PRELUDE = "@layer ds-base,legacy,ds-theme,ds-components,ds-motion;";

/**
 * Vite 8 / LightningCSS strips standalone `@layer a, b, c;` statements during production
 * minification, and route code-splitting emits chunk stylesheets (`ui-*.css`, `useModeHeader-*.css`)
 * before `index-*.css`. Without the order prelude at the start of emitted CSS chunks, the browser
 * registers `legacy` and `ds-components` before `ds-base`, causing `ds-base` button defaults to
 * override tabs, segmented controls, and command palette rows.
 */
function preserveCascadeLayerOrder() {
  return {
    name: "eurogas-preserve-cascade-layer-order",
    enforce: "post" as const,
    generateBundle(
      _options: unknown,
      bundle: Record<string, { type: string; fileName: string; source?: string | Uint8Array }>,
    ) {
      for (const asset of Object.values(bundle)) {
        if (asset.type !== "asset" || !asset.fileName.endsWith(".css")) continue;
        if (typeof asset.source !== "string") continue;
        if (!asset.source.includes("@layer ")) continue;
        if (asset.source.startsWith(CASCADE_LAYER_PRELUDE)) continue;
        asset.source = `${CASCADE_LAYER_PRELUDE}${asset.source}`;
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), bundledFontLicences(), preserveCascadeLayerOrder()],
  resolve: {
    alias: { "@": path.resolve(__dirname, "./src") },
  },
  server: {
    port: 3000,
    watch: {
      // Atomic editors briefly lock their hidden staging directory on Windows.
      // Watch the final source file, without opening those transient artifacts.
      ignored: [/[\\/]\.[^\\/]+\.tmpdir(?:[\\/]|$)/],
    },
    proxy: {
      "/api": "http://127.0.0.1:8000",
      // EUROGAS_API_PROXY_TARGET lets a second local stack run beside the default one.
      ...(process.env.EUROGAS_API_PROXY_TARGET ? { "/api": process.env.EUROGAS_API_PROXY_TARGET } : {}),
    },
  },
  // Name the runtime dependencies so the dev server pre-bundles them in its first pass. A
  // dependency it discovers later costs a second optimisation and a full page reload; on a
  // cold two-core CI runner that reload pushed the first paint past the acceptance sweep's
  // sign-in wait when the chart library was added.
  optimizeDeps: {
    include: [
      "react",
      "react-dom",
      "react-dom/client",
      "react-i18next",
      "i18next",
      "zustand",
      "maplibre-gl",
      "uplot",
    ],
  },
  build: {
    // Emit one stylesheet in deterministic import order (while keeping JS route code-splitting
    // intact) so lazy chunks cannot reorder CSS cascade layers or flash unstyled controls.
    cssCodeSplit: false,
    rollupOptions: {
      output: {
        manualChunks(moduleId) {
          if (!moduleId.includes("node_modules")) return undefined;
          if (moduleId.includes("maplibre-gl")) return "vendor-map";
          if (moduleId.includes("uplot")) return "vendor-chart";
          if (moduleId.includes("react-i18next") || moduleId.includes("i18next")) {
            return "vendor-i18n";
          }
          if (moduleId.includes("zustand")) return "vendor-state";
          if (moduleId.includes("react-dom") || moduleId.includes("react")) {
            return "vendor-react";
          }
          return undefined;
        },
      },
    },
    chunkSizeWarningLimit: 1200,
  },
});
