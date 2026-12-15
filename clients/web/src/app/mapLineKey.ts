/**
 * The map key's rows for the "Our book" view's lines: one row per line style actually on the
 * map, each with a swatch class (CSS in components/map-calm.css, same tokens and widths as the
 * canvas layers in components/mapScene/) and a label saying what the line means to a trader.
 * Kept free of React so a test can state which rows show in which state.
 */
import { periodFraction } from "./mapBookRelevance.ts";
import type { BookFlowLine } from "./mapLineGeometry.ts";

export type BookLineKeyId =
  | "book_flow"
  | "book_flow_ahead"
  | "reachable"
  | "opportunity_act"
  | "opportunity_watch"
  | "proposal_current"
  | "proposal_proposed";

export interface BookLineKeyRow {
  id: BookLineKeyId;
  /** The `line-swatch` modifier class. */
  swatch: string;
  /** The i18n key of the row's label. */
  labelKey: string;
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

/** The rows for the lines on the map now, in drawing order; none outside the book view. */
export function bookLineKeyRows(input: BookLineKeyInput): BookLineKeyRow[] {
  if (input.view !== "book") return [];
  const ids: BookLineKeyId[] = [];
  if (input.bookFlows.length > 0 && input.positionsOn) {
    ids.push("book_flow");
    // Only a flow part-way through its period is drawn dashed for the days still to deliver.
    const toGo = input.bookFlows.some((flow) => {
      const fraction = periodFraction(flow.period);
      return fraction !== null && fraction < 1;
    });
    if (toGo) ids.push("book_flow_ahead");
  }
  if (input.reachableCount > 0) ids.push("reachable");
  if (input.opportunities.some((line) => line.emphasis === "pop")) ids.push("opportunity_act");
  if (input.opportunities.some((line) => line.emphasis !== "pop")) ids.push("opportunity_watch");
  if (input.proposalCount > 0) ids.push("proposal_current", "proposal_proposed");
  return ids.map((id) => ({ id, ...ROWS[id] }));
}
