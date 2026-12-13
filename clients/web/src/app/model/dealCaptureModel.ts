/**
 * Deal capture on screen (Book → Blotter): the pure helpers the blotter and the end-of-day panel
 * share. The server sends money and volume as exact decimal text; these only format it for
 * display in the app's language and never add figures together.
 */
import type { BookingFieldDTO, DealImportDTO, DealPositionKindDTO, DealRowDTO, DealSourceDTO, OpenDifferenceDTO } from "../../api/deals.ts";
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
