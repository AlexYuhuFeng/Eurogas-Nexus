/**
 * How the organisation's market access list reads on screen (WB-12). The server says what is
 * in force on the gas day; nothing is worked out here but which words and tone to use.
 */
import type { MarketAccessRowDTO, MarketAccessState } from "@/api/marketAccess";
import type { StatusTone } from "@/components/ui/StatusBadge";

/** In force reads as settled; waiting reads as a watch; over or held back reads plain. */
export function stateTone(state: MarketAccessState): StatusTone {
  if (state === "in_force") return "ok";
  if (state === "pending" || state === "not_started" || state === "suspended") return "watch";
  return "neutral";
}

export function stateKey(state: MarketAccessState): string {
  return `market_access.state_${state}`;
}

export function kindKey(kind: string): string {
  return `market_access.kind_${kind}`;
}

/** The party as the list names it, and its other name where that says more. */
export function partyNames(row: Pick<MarketAccessRowDTO, "party" | "party_name">): { name: string; also: string | null } {
  const also = row.party_name && row.party_name.trim().toLowerCase() !== row.party.trim().toLowerCase() ? row.party_name : null;
  return { name: row.party, also };
}

/** A name the plan cannot look up limits nothing it was meant to open: say so on the row. */
export function nameNotKnown(row: Pick<MarketAccessRowDTO, "recognised">): boolean {
  return row.recognised === false;
}

/** The dates an access is stated for: both, one, or none ("" then). */
export function validText(
  row: Pick<MarketAccessRowDTO, "valid_from" | "valid_to">,
  day: (value: string) => string,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  if (row.valid_from && row.valid_to) return `${day(row.valid_from)} – ${day(row.valid_to)}`;
  if (row.valid_from) return t("market_access.from", { day: day(row.valid_from) });
  if (row.valid_to) return t("market_access.until", { day: day(row.valid_to) });
  return "";
}
