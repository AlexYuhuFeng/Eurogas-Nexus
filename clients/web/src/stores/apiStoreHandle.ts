/**
 * The api store, for module-level helpers in stores/apiRuntime.ts that read or write it outside an
 * action. stores/api.ts binds it once, right after creating the store; this keeps the runtime from
 * importing stores/api.ts (which imports the runtime).
 */

import type { StoreApi } from "zustand";

import type { ApiState } from "./apiState";

let bound: StoreApi<ApiState> | null = null;

export function bindApiStore(store: StoreApi<ApiState>): void {
  bound = store;
}

export function apiStore(): StoreApi<ApiState> {
  if (bound === null) throw new Error("the api store is used before stores/api.ts created it");
  return bound;
}
