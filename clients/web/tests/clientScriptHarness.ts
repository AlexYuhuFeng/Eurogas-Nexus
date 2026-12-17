import { readFileSync } from "node:fs";
import { stripTypeScriptTypes } from "node:module";

/**
 * Inline `src/api/client.ts` and its extracted local `./*.ts` runtime helpers into
 * a single executable JS script for isolated `vm.runInNewContext` unit tests.
 */
export function executableClientScript(): string {
  const apiDir = new URL("../src/api/", import.meta.url);
  const visited = new Set<string>();
  const chunks: string[] = [];

  function loadModule(relName: string): void {
    const normalized = relName.endsWith(".ts") ? relName : `${relName}.ts`;
    if (visited.has(normalized)) return;
    visited.add(normalized);

    const raw = readFileSync(new URL(normalized, apiDir), "utf8")
      .replace("import.meta.env.VITE_EUROGAS_API_BASE_URL", "undefined");
    const stripped = stripTypeScriptTypes(raw);

    // A local import or re-export (`export { a } from "./requestParams"`) inlines its module; the
    // names are then plain declarations of the one script.
    const body = stripped.replace(
      /^(?:import\s+[\s\S]*?|export\s*\{[^}]*\})\s+from\s+["']\.\/([^"']+)["'];?\s*$/gm,
      (_full, target: string) => {
        loadModule(target);
        return "";
      },
    );

    const noExports = body
      .replace(/^export\s+\{[\s\S]*?\};?\s*$/gm, "")
      .replace(/^export\s+/gm, "");
    chunks.push(noExports);
  }

  loadModule("client.ts");
  return chunks.join("\n");
}
