/**
 * The api store's source, for tests that check what the store's code does by reading it.
 *
 * The store is `stores/api.ts` (creation and initial state) with its runtime helpers, state type,
 * store handle and action slices beside it; a reading test checks the store as a whole, whichever
 * of those files a piece of it lives in.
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
