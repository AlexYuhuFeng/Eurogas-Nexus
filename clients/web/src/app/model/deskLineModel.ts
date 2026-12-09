/**
 * The desk line (design amendment 4): one compact line under the top bar, in every area, with
 * three figures a trader keeps an eye on wherever they are:
 *
 * - **P&L today**, marked as an estimate (the book's day change before the close of day), summed
 *   only where the hubs' units agree; otherwise per unit.
 * - **The largest mandate use**, or a breach when there is one (desk-wide, amendment 5).
 * - **The selected contract's net position** (the board's choice), else the front month's, per
 *   hub in its native unit: never a sum across hubs (review round 3, A4).
 *
 * Pure: takes the Today read and the board's choice; says "no source" rather than a zero.
 */
import type { DeskTodayDTO, TodayBookRowDTO, TodayBreachedLimitDTO, TodayKeyFiguresRowDTO } from "../../api/types/portfolio.ts";

/** The chosen contract's nets, read live (not a snapshot taken at the click). */
export interface DeskSelectionNets {
  contract: string;
  nets: { hub: string; net: number | null; unit: string | null }[];
  /** "reading" until the ladder answers; "no_deals" when the book holds none; "flat" when every net is zero. */
  state: "reading" | "no_deals" | "flat" | "held";
}

/**
 * The selected contract's net at each hub from the position ladder's board view
 * (`positionOnBoard`). `rowCount` is the ladder's row count: none means no deals, which is not
 * the same as a flat book (review item 8). Pure.
 */
export function selectionNets(
  contract: { key: string; label: string } | null,
  board: Record<string, Record<string, { net: number | null; unit: string }>> | null,
  rowCount: number | null,
  hubs: readonly string[],
): DeskSelectionNets | null {
  if (!contract) return null;
  if (board === null || rowCount === null) return { contract: contract.label, nets: [], state: "reading" };
  const row = board[contract.key] ?? {};
  const nets = hubs.map((hub) => ({ hub, net: row[hub]?.net ?? null, unit: row[hub]?.unit ?? null }));
  if (rowCount === 0) return { contract: contract.label, nets, state: "no_deals" };
  const held = nets.some((item) => item.net !== null && item.net !== 0);
  return { contract: contract.label, nets, state: held ? "held" : "flat" };
}

export interface DeskLineFigure {
  value: number | null;
  unit: string | null;
  label?: string;
  /** Simulated, stale or an estimate: what the mark beside it says. */
  estimate?: boolean;
  simulated?: boolean;
  stale?: boolean;
}

export interface DeskLine {
  pnl: DeskLineFigure[];
  /**
   * The tightest limit, labelled by what the server says it is (a credit line or a mandate); a
   * limit in breach takes its place, named by itself with its own reason and its own percentage
   * (none for a mandate breached by its scope): the breach wording, name and percentage always
   * describe one limit (audit EN-15). `breaches` counts every limit in breach; when the limit
   * shown is not in breach (an older server that does not name the breached one), the line
   * says that count on its own.
   */
  mandate: (DeskLineFigure & { name: string; kind: "credit" | "mandate"; limitKind: string; valuedAt: string | null; breach: boolean; breaches: number; status: string; reasons: TodayBreachedLimitDTO["breach_notes"] }) | null;
  position: (DeskLineFigure & { contract: string; selected: boolean; hubs: { hub: string; value: number | null; unit: string | null }[] }) | null;
}

function keyFigures(today: DeskTodayDTO | null | undefined): TodayKeyFiguresRowDTO | null {
  return (today?.rows?.find((row) => row?.key === "key_figures") as TodayKeyFiguresRowDTO | undefined) ?? null;
}

function bookRow(today: DeskTodayDTO | null | undefined): TodayBookRowDTO | null {
  return (today?.rows?.find((row) => row?.key === "book") as TodayBookRowDTO | undefined) ?? null;
}

const STALE = new Set(["stale", "late"]);

/**
 * Lines and mandates in breach, counted as the Limits page counts them (breach or expired), from
 * the server's own count where it gives one (review T20: one count from one source).
 */
export function limitsBreached(counts: { breach?: number; expired?: number; limits_breached?: number } | null | undefined): number {
  if (!counts) return 0;
  if (typeof counts.limits_breached === "number") return counts.limits_breached;
  return (counts.breach ?? 0) + (counts.expired ?? 0);
}

export function deskLine(
  today: DeskTodayDTO | null | undefined,
  selection: { contract: string | null; nets: { hub: string; net: number | null; unit: string | null }[]; selected?: boolean } | null,
): DeskLine {
  const book = bookRow(today);
  const byUnit = new Map<string, DeskLineFigure>();
  for (const hub of book?.hubs ?? []) {
    const change = hub.day_pnl_change;
    if (!change || "empty" in change || change.value === null || change.value === undefined) continue;
    const unit = change.unit || "";
    const entry = byUnit.get(unit) ?? { value: 0, unit, estimate: true, simulated: false, stale: false };
    entry.value = (entry.value ?? 0) + Number(change.value);
    entry.simulated = entry.simulated || Boolean(change.simulated);
    entry.stale = entry.stale || STALE.has(String(change.state ?? ""));
    byUnit.set(unit, entry);
  }
  const keys = keyFigures(today);
  const limit = keys?.tightest_limit ?? null;
  const inBreach = (status: string | undefined) => status === "breach" || status === "expired";
  // The largest use, unless another limit is in breach: then that limit, by its own name.
  const other = limit && !inBreach(limit.status) ? (limit.breached ?? []).find((item) => inBreach(item.status)) : undefined;
  const mandate = !limit
    ? null
    : other
      ? {
          name: other.name,
          kind: other.kind === "credit" ? ("credit" as const) : ("mandate" as const),
          limitKind: other.limit_kind ?? "limit",
          valuedAt: null,
          value: other.utilisation_pct ?? null,
          unit: "%",
          breach: true,
          breaches: limitsBreached(limit.counts),
          status: other.status,
          reasons: other.breach_notes ?? [],
          // A credit line valued at simulated marks says so wherever it is shown.
          simulated: Boolean(other.simulated),
        }
      : {
          name: limit.name,
          kind: limit.kind === "credit" ? ("credit" as const) : ("mandate" as const),
          // An older server that does not say what the limit is: "limit", never a guess (item 17).
          limitKind: limit.limit_kind ?? "limit",
          valuedAt: limit.valued_at ?? null,
          value: limit.utilisation_pct,
          unit: "%",
          breach: inBreach(limit.status),
          breaches: limitsBreached(limit.counts),
          status: limit.status,
          // By id: two limits can share a display name.
          reasons: (limit.breached ?? []).find((item) => item.kind === limit.kind && item.id !== null && item.id === limit.why?.id)?.breach_notes ?? [],
          simulated: Boolean(limit.simulated),
        };
  let position: DeskLine["position"] = null;
  if (selection?.contract) {
    const hubs = selection.nets.filter((item) => item.net !== null).map((item) => ({ hub: item.hub, value: item.net, unit: item.unit }));
    position = { contract: selection.contract, value: hubs.length ? hubs[0].value : null, unit: hubs[0]?.unit ?? null, selected: selection.selected ?? true, hubs };
  }
  return { pnl: [...byUnit.values()], mandate, position };
}

/**
 * What the limit item says beside its label, all of one limit (audit EN-15): its percentage
 * only when it has one, the reason it is in breach (expired, or the first declared breach), and
 * the count of limits in breach: "N breaches" with a breached limit shown, or on its own ("1
 * limit in breach") when the limit shown is only the largest use. Pure.
 */
export function deskLimitParts(mandate: DeskLine["mandate"]): {
  pct: number | null;
  reason: { kind: "expired" } | { kind: "note"; note: TodayBreachedLimitDTO["breach_notes"][number] } | null;
  count: { key: "deskline.breaches" | "deskline.limits_in_breach"; count: number } | null;
} {
  if (!mandate) return { pct: null, reason: null, count: null };
  const pct = mandate.value === null || mandate.value === undefined ? null : mandate.value;
  let reason: ReturnType<typeof deskLimitParts>["reason"] = null;
  if (mandate.breach) {
    if (mandate.status === "expired") reason = { kind: "expired" };
    else if (mandate.reasons.length > 0) reason = { kind: "note", note: mandate.reasons[0] };
  }
  const count = mandate.breach
    ? mandate.breaches > 1 ? { key: "deskline.breaches" as const, count: mandate.breaches } : null
    : mandate.breaches > 0 ? { key: "deskline.limits_in_breach" as const, count: mandate.breaches } : null;
  return { pct, reason, count };
}

/** How long a read may run before the desk line says it is not available (review round 3, A3). */
export const DESK_READ_TIMEOUT_MS = 30_000;

export type DeskReadState =
  | { kind: "reading" }
  | { kind: "ready" }
  | { kind: "kept"; atMs: number }
  | { kind: "unavailable"; reason: "error" | "timeout"; detail: string | null };

/**
 * What a desk-line figure may say about its read (review round 3, A3): the empty-state sentence
 * ("no deals captured yet") only after a successful read that returned nothing. Before that it
 * is "reading…", or the last known value with its age when one is kept; an error, or a read
 * still running after `DESK_READ_TIMEOUT_MS`, says "not available" with the reason. Pure.
 */
export function deskReadState(input: {
  hasData: boolean;
  loading: boolean;
  error: string | null;
  loadingSinceMs: number | null;
  keptAtMs: number | null;
  nowMs: number;
}): DeskReadState {
  if (input.hasData) return { kind: "ready" };
  if (input.keptAtMs !== null) return { kind: "kept", atMs: input.keptAtMs };
  if (input.error) return { kind: "unavailable", reason: "error", detail: input.error };
  if (input.loading && input.loadingSinceMs !== null && input.nowMs - input.loadingSinceMs >= DESK_READ_TIMEOUT_MS) {
    return { kind: "unavailable", reason: "timeout", detail: null };
  }
  return { kind: "reading" };
}
