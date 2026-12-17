/**
 * Loads the real api store for executable tests.
 *
 * `stores/api.ts` is loaded through the project's own Vite pipeline (TypeScript, the `@` alias)
 * with two modules swapped: `@/api/client`, the HTTP boundary, where each test hands in its own
 * deferred answers, and `zustand`, whose React entry would pull React into a Node process - the
 * vanilla store creator the store actually uses is the same one. Every call gets a fresh module
 * instance, so the module state the store keeps (lanes, generations, a queued re-read) starts
 * where the previous test left it: nowhere.
 */

import { readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer, type ViteDevServer } from "vite";

import type { DecisionActionState } from "../../src/app/model/decisionActionModel.ts";
import { apiRegistry, type MockApiCall, type MockApiHandler } from "./mockApiClient.ts";

const WEB_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const MOCK_CLIENT = path.join(WEB_ROOT, "tests", "support", "mockApiClient.ts");
const ZUSTAND_VANILLA = path.join(WEB_ROOT, "tests", "support", "zustandVanillaCreate.ts");

/**
 * `@/api/client` reaches the plugin either as written or already expanded by the `@` alias, so both
 * spellings map to the mock. A module path carrying an extension is left alone, which is how a test
 * loads the real client on purpose.
 */
function isMockedClientSpecifier(source: string): boolean {
  const normalized = source.replace(/\\/g, "/").toLowerCase();
  return (
    normalized === "@/api/client" ||
    normalized === path.join(WEB_ROOT, "src", "api", "client").replace(/\\/g, "/").toLowerCase()
  );
}

export interface Deferred<T> {
  readonly promise: Promise<T>;
  readonly resolve: (value: T) => void;
  readonly reject: (error: unknown) => void;
}

/** A promise the test settles itself, for answers that must land at a chosen moment. */
export function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

/** Let the store's own promises and the timers behind them run before the test looks. */
export function settle(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

export interface TradingContextValue {
  gasDay: string;
  deliveryProduct: string;
  hubId: string | null;
}

/** The store surface these tests drive (the real store, typed to what they read). */
export interface ApiStoreState {
  authState: string;
  tradingContext: TradingContextValue;
  /** In-flight activity of any kind, including on-demand actions. */
  loading: boolean;
  /** The store's shared, rendered-raw error string; the map's alert reads it. */
  error: string | null;
  /** The contract editor's save notice and stale-edit conflict flag. */
  contractSaveMessage: string | null;
  contractSaveConflict: boolean;
  /** The contract library, as the save's follow-up read or the workspace batch leaves it. */
  upstreamContracts: unknown[];
  /** The workspace batch (or its retry pass) is in flight. */
  workspaceLoading: boolean;
  /** How many workspace batches have committed for this session. */
  workspaceLoadsCommitted: number;
  dataStatus: "unknown" | "runtime" | "delayed" | "partial" | "unavailable";
  nodes: unknown[];
  /** The registry lane's rows, as the workspace batch and its retry pass leave them. */
  sources: unknown[];
  /** The operating board's two joined reads, as the batch and its retry pass leave them. */
  flows: unknown[];
  capacity: unknown[];
  marketContext: Record<string, unknown> | null;
  portfolioSnapshot: Record<string, unknown> | null;
  reviewContext: Record<string, unknown> | null;
  screenOrders: unknown[];
  marketQuotes: unknown[];
  reviewDecisions: unknown[];
  /** The pooled-resource view, as the portfolio projection (or a context clear) leaves it. */
  resourcePoolOptions: Record<string, unknown> | null;
  resourcePoolResult: unknown;
  routeRecommendation: unknown;
  /** The envelope metadata of the last committed on-demand answer. */
  meta: Record<string, unknown> | null;
  /** The two governed computes' own lifecycle lanes, as the store leaves them. */
  poolOptimizeAction: DecisionActionState;
  routeCompareAction: DecisionActionState;
  endpointMeta: Record<string, unknown>;
  endpointErrors: Record<string, string>;
  endpointErrorCodes: Record<string, string>;
  /** The bounded retry's bookkeeping: one attempt at a time, counted for the surface. */
  endpointRetryBusy: boolean;
  endpointRetryAttempts: number;
  endpointRetryLastAttemptAtUtc: string | null;
  fetchWorkspace: () => Promise<void>;
  fetchMe: () => Promise<void>;
  subscribeDecisionStreams: () => void;
  refreshMarketData: () => Promise<void>;
  /** The board's retry of the market read (abandons the one in flight). */
  retryMarketData: () => Promise<void>;
  /** When the market read in flight was issued (epoch ms), null while none is. */
  marketReadStartedAtMs: number | null;
  fetchReviewContext: () => Promise<void>;
  retryFailedWorkspaceEndpoints: () => Promise<void>;
  optimizeResourcePool: (
    request: Record<string, unknown>,
    contextKey: string,
    options?: { timeoutMs?: number },
  ) => Promise<void>;
  recommendRouteAllocation: (
    request: Record<string, unknown>,
    contextKey: string,
    options?: { timeoutMs?: number },
  ) => Promise<void>;
  publishTradingContext: (context: TradingContextValue) => void;
  refetchTradingContextProjections: () => Promise<void>;
  saveDraftContract: (
    contract: Record<string, unknown>,
  ) => Promise<Record<string, unknown> | null>;
  clearContractSaveFeedback: () => void;
}

export interface TestApiStore {
  getState: () => ApiStoreState;
  setState: (patch: Partial<ApiStoreState>) => void;
}

export interface ApiStoreHarness {
  readonly store: TestApiStore;
  /** Every endpoint request the store issued, in order. */
  readonly calls: MockApiCall[];
  /** Answer one endpoint; the default for an endpoint nobody answers is an empty envelope. */
  answer(method: string, handler: MockApiHandler): void;
  /** Load one client module through the same pipeline (aliases and TypeScript, nothing mocked). */
  load<T>(modulePath: string): Promise<T>;
}

/**
 * A load that never settles is a harness failure, not a slow assertion. The bound is far above
 * the sub-second loads this suite observes; it exists so a stuck Vite pipeline reports the stage
 * that stuck instead of leaving a test child alive with no output.
 */
const LOAD_TIMEOUT_MS = 30_000;

function withLoadTimeout<T>(
  operation: Promise<T>,
  stage: string,
  onTimeout?: () => void,
): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => {
      onTimeout?.();
      reject(
        new Error(
          `apiStoreHarness: ${stage} did not settle within ${LOAD_TIMEOUT_MS}ms. ` +
            "The Vite test module pipeline is stuck; this is a harness failure, not a retry.",
        ),
      );
    }, LOAD_TIMEOUT_MS);
  });
  return Promise.race([operation, timeout]).finally(() => {
    if (timer !== undefined) clearTimeout(timer);
  });
}

/**
 * The cache is process-local, under the ignored `node_modules` tree, so parallel `node --test`
 * children never race on Vite's default shared `node_modules/.vite` optimizer metadata.
 */
const CACHE_DIR = path.join(
  WEB_ROOT,
  "node_modules",
  ".vite-test-cache",
  `${process.pid}-${Date.now()}`,
);

let serverPromise: Promise<ViteDevServer> | null = null;
let storeLoadCount = 0;

/**
 * One middleware-mode server per test process. It owns no port. Dependency discovery and the
 * dev watcher are off: the harness only needs `ssrLoadModule`, which reads the module graph
 * directly, and the tests never edit files while a server is running.
 */
function harnessServer(): Promise<ViteDevServer> {
  if (serverPromise) return serverPromise;
  const start = createServer({
    configFile: false,
    root: WEB_ROOT,
    cacheDir: CACHE_DIR,
    logLevel: "silent",
    server: {
      middlewareMode: true,
      // No HMR is expected in a test process; a watcher per parallel child is pure contention
      // on Windows and can keep the child alive during shutdown.
      watch: null,
    },
    appType: "custom",
    // Skip only cold-start discovery/scanning. Real SSR still resolves and loads source modules
    // and externalized dependencies; this harness has no CJS dependency that needs pre-bundling.
    optimizeDeps: { noDiscovery: true },
    // The harness also loads TSX modules for render-level tests. State the JSX runtime explicitly
    // so the test server does not depend on a framework plugin being present.
    esbuild: { jsx: "automatic", jsxImportSource: "react" },
    resolve: { alias: { "@": path.join(WEB_ROOT, "src") } },
    plugins: [
      {
        name: "eurogas-store-test-modules",
        enforce: "pre",
        resolveId(source: string) {
          if (source === "zustand") return ZUSTAND_VANILLA;
          if (isMockedClientSpecifier(source)) return MOCK_CLIENT;
          return null;
        },
      },
    ],
  });
  let abandoned = false;
  const pending = withLoadTimeout(start, "Vite test server initialization", () => {
    abandoned = true;
  });
  serverPromise = pending;
  // A timed-out initialization can still complete later. Close that server instead of leaking
  // it; the normal path closes through closeApiStoreHarness().
  void start
    .then((server) => (abandoned ? server.close() : undefined))
    .catch(() => {});
  return pending;
}

/**
 * The store is `stores/api.ts` with the modules split out of it: its runtime (lanes, generations,
 * sequences), the store handle and the action slices. The load's query string makes `api.ts` a
 * new instance; these are invalidated so they are re-executed with it, and the module state the
 * store keeps starts fresh for every load, as it did when it all lived in `api.ts`.
 */
function freshStoreModules(vite: ViteDevServer): void {
  const stores = path.join(WEB_ROOT, "src", "stores");
  const files = [
    path.join(stores, "apiRuntime.ts"),
    path.join(stores, "apiStoreHandle.ts"),
    ...readdirSync(path.join(stores, "slices"))
      .filter((name) => name.endsWith(".ts"))
      .map((name) => path.join(stores, "slices", name)),
  ];
  for (const file of files) {
    for (const node of vite.moduleGraph.getModulesByFile(file) ?? []) {
      vite.moduleGraph.invalidateModule(node);
    }
  }
}

export async function loadApiStore(): Promise<ApiStoreHarness> {
  const vite = await harnessServer();
  const registry = apiRegistry();
  registry.calls.length = 0;
  registry.streamCloses.length = 0;
  for (const method of Object.keys(registry.handlers)) delete registry.handlers[method];
  for (const path of Object.keys(registry.streams)) delete registry.streams[path];
  // Identity resolves before any workspace batch, and the batch's own follow-up identity read must
  // find a session: an unexpected 401 would reset the store mid-test. The other two are the batch
  // keys whose slice the store derives from a nested payload, so an unanswered read says "nothing"
  // in the shape those edges expect rather than making the batch throw.
  registry.handlers.me = () => ({
    data: { principal_id: "test-principal", roles: [], permissions: [] },
    meta: {},
  });
  registry.handlers.routeCandidates = () => ({ data: { route_candidates: [] }, meta: {} });
  registry.handlers.tsoTariffs = () => ({ data: { tariffs: [] }, meta: {} });
  // The market lane writes these two slices straight from the envelope, so an unanswered read says
  // "an empty list" rather than handing `null` to code that maps over it.
  registry.handlers.fxRates = () => ({ data: [], meta: {} });
  registry.handlers.sources = () => ({ data: [], meta: {} });
  storeLoadCount += 1;
  freshStoreModules(vite);
  const module = (await withLoadTimeout(
    vite.ssrLoadModule(`/src/stores/api.ts?storeTest=${storeLoadCount}`),
    `SSR load of /src/stores/api.ts?storeTest=${storeLoadCount}`,
  )) as {
    useApiStore: TestApiStore;
  };
  return {
    store: module.useApiStore,
    calls: registry.calls,
    answer: (method, handler) => {
      registry.handlers[method] = handler;
    },
    load: <T>(modulePath: string) =>
      withLoadTimeout(
        vite.ssrLoadModule(modulePath),
        `SSR load of ${modulePath}`,
      ) as Promise<T>,
  };
}

/** Close the one server this harness started; it owns no port and no filesystem cache cleanup. */
export async function closeApiStoreHarness(): Promise<void> {
  const server = serverPromise;
  serverPromise = null;
  if (!server) return;
  const vite = await server;
  await vite.close();
}
