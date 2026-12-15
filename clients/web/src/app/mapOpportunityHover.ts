/**
 * What hovering an opportunity's line on the book map says: the same words and figures as the
 * Opportunities list and card (state wording, the server's headline, simulated mark, the window
 * to act), so a line explains itself without a click. No arithmetic here: every figure is the
 * server's, formatted by the list's own helpers.
 */
import type { BookOpportunityPathDTO } from "../api/types/portfolio.ts";
import { benefitLabel, opportunityLabel, windowLeft, type Translate } from "./mapBookRelevance.ts";

export interface OpportunityHoverCard {
  /** The opportunity's own claim, as the card's heading. */
  title: string;
  /** "Actionable", "Watching", ... as the list words it. */
  state: string;
  /** "TTF → THE". */
  route: string;
  /** The headline as the list labels it ("L +1.250 EUR/MWh sim"). */
  value: string;
  /** "Window closes in 2 h 10 min" / "Window closed"; null when the record states none. */
  deadline: string | null;
  /** "14 periods on this path" when one line stands for several; else null. */
  periods: string | null;
  /** "Click to open". */
  action: string;
}

export function opportunityHoverCard(
  item: BookOpportunityPathDTO,
  members: number,
  t: Translate,
  nowMs: number,
): OpportunityHoverCard {
  const left = windowLeft(item.window_closes_utc, nowMs);
  return {
    title: item.claim,
    state: t(`map.book.opportunity_state.${item.state}`),
    route: `${item.from_hub} → ${item.to_hub}`,
    value: item.proposal ? benefitLabel(item, t) : opportunityLabel(item),
    deadline: item.window_closes_utc ? (left ? t("map.book.window_closes", { time: left }) : t("map.book.window_closed")) : null,
    periods: members > 1 ? t("map.book.hover_periods", { count: members }) : null,
    action: t("map.book.hover_open"),
  };
}

/** The popup's markup; `escape` is the map's own HTML escaper. */
export function opportunityHoverHtml(card: OpportunityHoverCard, escape: (value: unknown) => string): string {
  const lines = [`${escape(card.state)} · ${escape(card.route)}`, escape(card.value)];
  if (card.deadline) lines.push(escape(card.deadline));
  if (card.periods) lines.push(escape(card.periods));
  lines.push(escape(card.action));
  return (
    `<div class="node-popup situation-card map-opportunity-hover" data-opportunity-hover><strong>${escape(card.title)}</strong>`
    + lines.map((line) => `<small>${line}</small>`).join("")
    + "</div>"
  );
}

/** The card for an opportunity id (a line's lead or a proposal's); null when it is not in the book. */
export function opportunityHoverFor(
  opportunities: readonly BookOpportunityPathDTO[] | undefined,
  opportunityId: string,
  t: Translate,
  nowMs: number,
): OpportunityHoverCard | null {
  const item = (opportunities ?? []).find((entry) => entry.opportunity_id === opportunityId);
  if (!item) return null;
  const key = `${item.type_code}|${item.path_node_ids.join(">")}`;
  const members = (opportunities ?? []).filter((entry) => `${entry.type_code}|${entry.path_node_ids.join(">")}` === key).length;
  return opportunityHoverCard(item, item.proposal ? 1 : members, t, nowMs);
}
