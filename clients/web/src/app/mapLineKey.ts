/**
 * The map key's rows for every line the map draws, in both views: one row per line style actually on the
 * map, each with a swatch class (CSS in components/map-calm.css, same tokens and widths as the
 * canvas layers in components/mapScene/) and a label saying what the line means to a trader.
 * Kept free of React so a test can state which rows show in which state.
 */
import { periodFraction } from "./mapBookRelevance.ts";
import type { BookFlowLine } from "./mapLineGeometry.ts";

export type NetworkLineKeyId =
  | "corridor"
  | "corridor_schematic"
  | "corridor_out"
  | "pipeline_flow"
  | "cargo_sailed"
  | "cargo_ahead"
  | "pipeline_surveyed"
  | "connection"
  | "context"
  | "indicative";

export type BookLineKeyId =
  | "book_flow"
  | "book_flow_ahead"
  | "reachable"
  | "opportunity_act"
  | "opportunity_watch"
  | "proposal_current"
  | "proposal_proposed";

export interface BookLineKeyRow {
  id: BookLineKeyId | NetworkLineKeyId;
  /** The `line-swatch` modifier class. */
  swatch: string;
  /** The i18n key of the row's label. */
  labelKey: string;
  /** The i18n key of the longer explanation shown as the row's tooltip, when it has one. */
  titleKey?: string;
}

export interface BookLineKeyInput {
  view: "network" | "book";
  /** The "Our positions" layer chip is on. */
  positionsOn: boolean;
  bookFlows: ReadonlyArray<Pick<BookFlowLine, "period">>;
  reachableCount: number;
  opportunities: ReadonlyArray<{ emphasis: "pop" | "outline" | "quiet" }>;
  proposalCount: number;
}

const ROWS: Record<BookLineKeyId, Omit<BookLineKeyRow, "id">> = {
  book_flow: { swatch: "flow", labelKey: "map.key.book_flow" },
  book_flow_ahead: { swatch: "flow-ahead", labelKey: "map.key.book_flow_ahead" },
  reachable: { swatch: "reachable", labelKey: "map.key.reachable" },
  opportunity_act: { swatch: "opportunity", labelKey: "map.key.opportunity_act" },
  opportunity_watch: { swatch: "opportunity-watch", labelKey: "map.key.opportunity_watch" },
  proposal_current: { swatch: "proposal-current", labelKey: "map.key.proposal_current" },
  proposal_proposed: { swatch: "proposal-proposed", labelKey: "map.key.proposal_proposed" },
};

/**
 * The rows for the book's lines on the map now, in drawing order. Our contracts' priced routes
 * are drawn in both views (whenever the "Our positions" layer is on); the dashed days still to
 * deliver, the reachable areas, the opportunities and the re-routes are the book view's.
 */
export function bookLineKeyRows(input: BookLineKeyInput): BookLineKeyRow[] {
  const book = input.view === "book";
  const ids: BookLineKeyId[] = [];
  if (input.bookFlows.length > 0 && input.positionsOn) {
    ids.push("book_flow");
    // Only a flow part-way through its period is drawn dashed for the days still to deliver, and
    // only the book view splits a flow at the share delivered.
    const toGo = book && input.bookFlows.some((flow) => {
      const fraction = periodFraction(flow.period);
      return fraction !== null && fraction < 1;
    });
    if (toGo) ids.push("book_flow_ahead");
  }
  if (!book) return ids.map((id) => ({ id, ...ROWS[id] }));
  if (input.reachableCount > 0) ids.push("reachable");
  if (input.opportunities.some((line) => line.emphasis === "pop")) ids.push("opportunity_act");
  if (input.opportunities.some((line) => line.emphasis !== "pop")) ids.push("opportunity_watch");
  if (input.proposalCount > 0) ids.push("proposal_current", "proposal_proposed");
  return ids.map((id) => ({ id, ...ROWS[id] }));
}

/** What the page knows about the lines it draws outside the book (counts, never figures). */
export interface NetworkLineKeyInput {
  view: "network" | "book";
  /** The layer chips that are on. */
  layers: readonly string[];
  /** Supply corridors as drawn: in service (of which dashed, schematic paths) and not in service. */
  corridors: { inService: number; inServiceSchematic: number; notInService: number };
  /** An own cargo has a sailed track on the map. */
  ownCargoSailed: boolean;
  /** An own laden cargo has its indicative sea route to the terminal on the map. */
  ownCargoAhead: boolean;
  /** Pipelines carrying a live physical flow today. */
  livePipelineFlows: number;
  surveyedPipelines: number;
  connections: number;
  indicativeRoutes: number;
}

const NETWORK_ROWS: Record<NetworkLineKeyId, Omit<BookLineKeyRow, "id">> = {
  corridor: { swatch: "corridor", labelKey: "map.key.corridor", titleKey: "map.key.corridor_detail" },
  corridor_schematic: { swatch: "corridor-schematic", labelKey: "map.key.corridor_schematic" },
  corridor_out: { swatch: "corridor-out", labelKey: "map.key.corridor_out" },
  pipeline_flow: { swatch: "pipeline-flow", labelKey: "map.key.pipeline_flow" },
  cargo_sailed: { swatch: "sailed", labelKey: "map.key.sailed" },
  cargo_ahead: { swatch: "ahead", labelKey: "map.key.ahead" },
  pipeline_surveyed: { swatch: "verified", labelKey: "map.key.pipeline" },
  connection: { swatch: "link", labelKey: "map.key.connection" },
  context: { swatch: "context", labelKey: "map.key.context_pipelines" },
  indicative: { swatch: "indicative", labelKey: "map.indicative_route_lines" },
};

/**
 * Which of an own cargo's two lines are drawn, by the rules app/mapSituation.ts draws them by:
 * the sailed track needs a position history, the sea route a laden cargo with a place and a
 * destination.
 */
export function ownCargoLines(
  cargoes: ReadonlyArray<{
    own: boolean;
    status: string;
    track: ReadonlyArray<unknown>;
    position?: unknown;
    origin?: unknown;
    destination?: unknown;
  }>,
): { sailed: boolean; ahead: boolean } {
  const own = cargoes.filter((cargo) => cargo.own);
  return {
    sailed: own.some((cargo) => cargo.track.length > 1),
    ahead: own.some((cargo) => {
      const at = cargo.position ?? (cargo.status === "loading" ? cargo.origin : null)
        ?? (cargo.status === "discharging" || cargo.status === "delivered" ? cargo.destination : null);
      return Boolean(at && cargo.destination && cargo.status === "laden");
    }),
  };
}

/** The rows for the non-book lines on the map now, in the order the key lists them. */
export function networkLineKeyRows(input: NetworkLineKeyInput): BookLineKeyRow[] {
  const ids: NetworkLineKeyId[] = [];
  if (input.layers.includes("corridors")) {
    if (input.corridors.inService - input.corridors.inServiceSchematic > 0) ids.push("corridor");
    if (input.corridors.inServiceSchematic > 0) ids.push("corridor_schematic");
    if (input.corridors.notInService > 0) ids.push("corridor_out");
  }
  if (input.layers.includes("flows") && input.livePipelineFlows > 0) ids.push("pipeline_flow");
  if (input.layers.includes("cargoes") && input.ownCargoSailed) ids.push("cargo_sailed");
  if (input.layers.includes("cargoes") && input.ownCargoAhead) ids.push("cargo_ahead");
  if (input.surveyedPipelines > 0) ids.push("pipeline_surveyed");
  if (input.connections > 0) ids.push("connection");
  if (input.layers.includes("routes") && input.view === "network") ids.push("context");
  if (input.indicativeRoutes > 0) ids.push("indicative");
  return ids.map((id) => ({ id, ...NETWORK_ROWS[id] }));
}

/** Every line row for the map now: the network's lines, then the book's. */
export function lineKeyRows(network: NetworkLineKeyInput, book: BookLineKeyInput): BookLineKeyRow[] {
  return [...networkLineKeyRows(network), ...bookLineKeyRows(book)];
}
