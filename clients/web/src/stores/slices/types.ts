/** The store's set and get, as zustand hands them to the creator. */

import type { StoreApi } from "zustand";

import type { ApiState } from "../apiState";

export type StoreSet = StoreApi<ApiState>["setState"];
export type StoreGet = StoreApi<ApiState>["getState"];
