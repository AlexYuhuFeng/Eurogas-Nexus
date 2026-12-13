/**
 * Deal capture on screen (Book → Trades and Book → Close the business day): the pure helpers the
 * Trades panel and the close share. The server sends money and volume as exact decimal text; these only format it for
 * display in the app's language and never add figures together.
 */
import type {
  BookingFieldDTO,
  DealImportDTO,
  DealPositionKindDTO,
  DealRowDTO,
  DealSourceDTO,
  OpenDifferenceDTO,
  TradeDecisionChoiceDTO,
  TradeDecisionDTO,
  TradeFeedsDTO,
} from "../../api/deals.ts";
import { formatAmount } from "../time/valueFormat.ts";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** One sentence per row the reader made an assumption for ("line 3: price unit not stated…"). */
export function importNoteLines(result: Pick<DealImportDTO, "deals">, t: Translate): string[] {
  const lines: string[] = [];
  for (const deal of result.deals ?? []) {
    for (const note of deal.notes ?? []) {
      lines.push(t(`deals.note.${note.code}`, { defaultValue: note.text, line: deal.line ?? "–", value: note.value }));
    }
  }
  return lines;
}

/** Today's trade date in UTC (the server's default too). */
export function todayIso(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

/** An exact decimal from the server, shown in the app's language (display only). */
export function shownDecimal(text: string | null | undefined, language: string, digits: number): string {
  if (text === null || text === undefined || text === "") return "–";
  const value = Number(text);
  return Number.isFinite(value) ? formatAmount(value, language, digits) : text;
}

/** Where a deal came from, in one short phrase: the file and line, by hand, or the ETRM's booking. */
export function dealSourceText(row: { source: DealSourceDTO }, t: Translate): string {
  if (row.source.kind === "manual") return t("deals.source_manual", { who: row.source.entered_by ?? "" });
  if (row.source.kind === "phone") {
    return row.source.call_reference
      ? t("deals.source_phone_call", { who: row.source.entered_by ?? "", call: row.source.call_reference })
      : t("deals.source_phone", { who: row.source.entered_by ?? "" });
  }
  if (row.source.kind === "etrm") return t("deals.source_etrm", { booking: row.source.booking_id ?? "", who: row.source.entered_by ?? "" });
  return t("deals.source_file", { file: row.source.file_name ?? "", line: row.source.line ?? "" });
}

/** Why a deal counts as physical or financial: chosen by hand (by whom), stated, or the rule. */
export function positionKindText(kind: DealPositionKindDTO | null | undefined, t: Translate): string {
  if (!kind) return "";
  switch (kind.basis) {
    case "entered_by_hand":
      return t("deals.kind_basis.entered_by_hand", { who: kind.rule ?? "" });
    case "stated_on_deal":
      return t("deals.kind_basis.stated_on_deal");
    case "rule":
      return kind.rule_kind === "financial_until_delivery"
        ? t("deals.kind_basis.until_delivery", { rule: kind.rule ?? "" })
        : t("deals.kind_basis.rule", { rule: kind.rule ?? "" });
    default:
      return t("deals.kind_basis.default");
  }
}

/** A live trade the ETRM has not booked yet: the blotter marks it "Provisional". */
export function isProvisional(row: { status: string; booking_state?: string | null }): boolean {
  return row.status === "live" && (row.booking_state ?? "provisional") === "provisional";
}

type EtrmRow = Pick<DealRowDTO, "status" | "origin"> & {
  booking_state?: string | null;
  etrm_state?: string | null;
  ticket_id?: string | null;
};

/**
 * What one quiet badge shows about the ETRM for a live trade: "provisional", "ticket_made" (an ETRM
 * ticket was made, not booked yet), or nothing once booked. A cancelled trade shows nothing.
 */
export function etrmBadge(row: EtrmRow): "provisional" | "ticket_made" | null {
  if (!isProvisional(row)) return null;
  return row.etrm_state === "ticket_made" || row.ticket_id ? "ticket_made" : "provisional";
}

/** A live, provisional phone trade with no ETRM ticket yet: "Make ETRM ticket" is offered. */
export function canMakeTicket(row: EtrmRow): boolean {
  return row.origin === "phone" && etrmBadge(row) === "provisional";
}

/** A phone trade whose ticket was made and the ETRM has not booked: it can be made again, on purpose. */
export function canMakeTicketAgain(row: EtrmRow): boolean {
  return row.origin === "phone" && etrmBadge(row) === "ticket_made";
}

/** The day's phone trades that still need a ticket, in the blotter's order. */
export function ticketableKeys(rows: readonly (EtrmRow & { deal_key: string })[]): string[] {
  return rows.filter(canMakeTicket).map((row) => row.deal_key);
}

/**
 * The trades a "possible duplicate" answer names (409 possible_duplicate_trade), or null when the
 * failure is another one. The trader then keeps both or cancels.
 */
export function duplicateTrades(failure: unknown): DealRowDTO[] | null {
  const detail = (failure as { detail?: unknown } | null)?.detail as { code?: string; trades?: DealRowDTO[] } | undefined;
  return detail?.code === "possible_duplicate_trade" && Array.isArray(detail.trades) ? detail.trades : null;
}

/** One field of an open difference: the field, ours and the ETRM's value. */
export function fieldText(item: BookingFieldDTO, t: Translate): string {
  const unit = item.unit ? ` ${item.unit}` : "";
  return t("eod.detail.field", { field: t(`eod.field.${item.field}`), ours: `${item.ours ?? "–"}${unit}`, etrm: `${item.etrm ?? "–"}${unit}` });
}

/** One line for an open difference: each differing field, or what the one side holds. */
export function differenceText(item: OpenDifferenceDTO, t: Translate): string {
  if (item.kind === "field_differs") return item.fields.map((field) => fieldText(field, t)).join("; ");
  const side = item.kind === "etrm_only" ? item.booking : item.trade;
  if (!side) return "";
  return t("eod.detail.side", {
    side: String(side.side ?? ""),
    mwh: String(side.total_mwh ?? ""),
    price: String(side.price_per_mwh ?? ""),
    currency: String(side.currency ?? ""),
  });
}

/** The close needs a note while any difference is open; with none, it needs nothing. */
export function closeNeedsNote(differences: readonly OpenDifferenceDTO[], note: string): boolean {
  return differences.length > 0 && !note.trim();
}

/* ------------------------------------------------------------------ Trades (ADR 44, slice 3) */

/** The trades a "Differs" difference names: the ETRM booked them with other fields (settled on Close). */
export function differingKeys(differences: readonly OpenDifferenceDTO[] | null | undefined): ReadonlySet<string> {
  return new Set((differences ?? []).filter((item) => item.kind === "field_differs" && item.deal_key).map((item) => item.deal_key as string));
}

export type EtrmColumn = "provisional" | "ticket_made" | "booked" | "differs";

/**
 * The Trades page's ETRM column for a trade: Provisional, Ticket in file (an ETRM ticket was made,
 * not booked yet), Booked (with the ETRM's reference) or Differs (the ETRM booked it with other
 * fields; settled on Close). A cancelled trade has none.
 */
export function etrmColumn(row: EtrmRow & { deal_key: string }, differing: ReadonlySet<string> = new Set()): EtrmColumn | null {
  if (row.status !== "live") return null;
  if (differing.has(row.deal_key)) return "differs";
  if ((row.booking_state ?? "provisional") === "booked" || row.etrm_state === "booked") return "booked";
  return etrmBadge(row);
}

export type FeedState = "not_connected" | "delayed" | "live";

/**
 * How trades reach the desk, for the Trades page's header: no trade feed connected (this release's
 * state: screen trades come from export files), a feed delayed, or every feed live.
 */
export function feedState(feeds: TradeFeedsDTO | null | undefined): { state: FeedState; delayed: string[] } {
  const list = feeds?.feeds ?? [];
  if (!list.length) return { state: "not_connected", delayed: [] };
  const delayed = list.filter((feed) => feed.state === "delayed").map((feed) => feed.name);
  return { state: delayed.length ? "delayed" : "live", delayed };
}

/** A live trade the ETRM has not booked: its trader and book can be assigned here. */
export function canAssign(row: { status: string; booking_state?: string | null }): boolean {
  return isProvisional(row);
}

/** Look-alike trades nobody kept apart: possibly the same trade twice (on the feed and by phone). */
export function sameTradeTwice(row: { status: string; same_as?: readonly string[] | null }): boolean {
  return row.status === "live" && (row.same_as?.length ?? 0) > 0;
}

/** A decision as one select value ("opportunity:opp-1"); "" for none. */
export function decisionValue(decision: Pick<TradeDecisionDTO, "kind" | "ref"> | null | undefined): string {
  return decision ? `${decision.kind}:${decision.ref}` : "";
}

/** A select value back to a decision, or null for none or a value that names no kind. */
export function parseDecisionValue(value: string): Pick<TradeDecisionChoiceDTO, "kind" | "ref"> | null {
  const at = value.indexOf(":");
  if (at < 0) return null;
  const kind = value.slice(0, at);
  const ref = value.slice(at + 1);
  return (kind === "opportunity" || kind === "hedge_band") && ref ? { kind, ref } : null;
}

/** The decision's name in words, or its id when the caller cannot see it. */
export function decisionText(decision: TradeDecisionDTO | null | undefined, t: Translate): string {
  if (!decision) return "";
  return t(`trades.decision.${decision.kind}`, { name: decision.label || decision.ref });
}
