/**
 * Web client source read as text, for tests that check what the code does by reading it.
 *
 * Several modules were split into a module and the parts beside it (Wave 19B): the api store
 * (`stores/api.ts` with its runtime, state type, handle and action slices), the api client
 * (`api/client.ts` with its route-group modules) and the operations screen. A reading test checks
 * each as a whole, whichever file a piece of it lives in.
 */

import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const STORES = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "stores");
const STORE_FILES = ["api.ts", "apiRuntime.ts", "apiState.ts", "apiStoreHandle.ts"];

export function readStoreSource(): string {
  const slices = readdirSync(path.join(STORES, "slices"))
    .filter((name) => name.endsWith(".ts"))
    .sort()
    .map((name) => path.join("slices", name));
  return [...STORE_FILES, ...slices]
    .map((relative) => readFileSync(path.join(STORES, relative), "utf8"))
    .join("\n");
}

const API = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "api");

/**
 * The api client's source: `api/client.ts` (transport, auth, streams) and the route-group modules
 * its `api` object is built from (`deskApi.ts`, `marketApi.ts`, `requestParams.ts`, ...).
 */
export function readClientSource(): string {
  const siblings = readdirSync(API)
    .filter((name) => name.endsWith(".ts") && name !== "client.ts")
    .sort();
  return ["client.ts", ...siblings].map((name) => readFileSync(path.join(API, name), "utf8")).join("\n");
}

const OPERATIONS = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  "..",
  "..",
  "src",
  "components",
  "operations",
);

/**
 * The operations screen's source: `OperationsScreen.tsx` and the parts split out of it (its
 * tables, review sheet, detail panes and shared helpers).
 */
export function readOperationsScreenSource(): string {
  const parts = [
    "OperationsScreen.tsx",
    "operationsShared.ts",
    "OperationsTables.tsx",
    "OperationsSheet.tsx",
    "OperationsDetails.tsx",
  ];
  return parts.map((name) => readFileSync(path.join(OPERATIONS, name), "utf8")).join("\n");
}

const COMPONENTS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", "src", "components");

/**
 * The network map's source: `GasNetworkMap.tsx` and its `mapScene/` modules (layer hooks, the map
 * instance, its model and the content it derives).
 */
export function readGasNetworkMapSource(): string {
  const scene = readdirSync(path.join(COMPONENTS, "mapScene"))
    .filter((name) => /\.tsx?$/.test(name))
    .sort()
    .map((name) => path.join("mapScene", name));
  return ["GasNetworkMap.tsx", ...scene]
    .map((relative) => readFileSync(path.join(COMPONENTS, relative), "utf8"))
    .join("\n");
}
