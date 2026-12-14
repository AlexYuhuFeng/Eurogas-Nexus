/**
 * The what-if on the whole book (WB-10): presentation rules only. The answer is the
 * server's (`application/whole_book_what_if.py`); this file builds the question from what
 * the book offers and picks words for the answer. No figure is worked out here.
 */
import type {
  WholeBookAddCargoBody,
  WholeBookAgainstDTO,
  WholeBookAppliedChangeDTO,
  WholeBookCargoChoicesDTO,
  WholeBookChangeBody,
  WholeBookChoicesDTO,
  WholeBookFixed,
  WholeBookLimitsBody,
  WholeBookPriceTermsBody,
  WholeBookWhatIfBody,
} from "@/api/wholeBook";

export type ChangeKind = WholeBookChangeBody["kind"];

/** The most changes one question carries (the server's own limit). */
export const MAX_CHANGES = 12;

/** A change as the form holds it before it joins the question. */
export interface ChangeDraft {
  kind: ChangeKind;
  target: string;
  /** cancel: the first gas day the line is gone. */
  fromDay: string;
  /** delay: gas days later, as typed. */
  days: string;
  /** outage: its gas days and what is still available, as typed. */
  firstDay: string;
  lastDay: string;
  availablePct: string;
}

export interface TargetOption {
  value: string;
  label: string;
}

/** What a change of this kind can name: a line of the book, or for an outage a route as well. */
export function targetOptions(choices: Pick<WholeBookChoicesDTO, "lines" | "routes">, kind: ChangeKind): TargetOption[] {
  const lines = choices.lines.map((line) => ({ value: line.target, label: `${line.label} · ${line.at}` }));
  if (kind !== "outage") return lines;
  return [...choices.routes.map((route) => ({ value: route.target, label: route.label })), ...lines];
}

/** A fresh change of a kind, on the first thing it can name and the plan's first gas day. */
export function emptyDraft(choices: Pick<WholeBookChoicesDTO, "lines" | "routes" | "days">, kind: ChangeKind): ChangeDraft {
  const first = choices.days[0] ?? "";
  return { kind, target: targetOptions(choices, kind)[0]?.value ?? "", fromDay: first, days: "1", firstDay: first, lastDay: first, availablePct: "0" };
}

function whole(text: string): number | null {
  return /^\d{1,3}$/.test(text.trim()) ? Number(text.trim()) : null;
}

/**
 * The change a draft asks for, or null while it is not one yet: nothing named, a delay that is
 * not 1 to the plan's last gas day, an outage that ends before it starts or leaves more than
 * all of the capacity.
 */
export function changeBody(draft: ChangeDraft, days: readonly string[]): WholeBookChangeBody | null {
  if (!draft.target) return null;
  if (draft.kind === "cancel") {
    if (!days.includes(draft.fromDay)) return null;
    return draft.fromDay === days[0] ? { kind: "cancel", target: draft.target } : { kind: "cancel", target: draft.target, from_day: draft.fromDay };
  }
  if (draft.kind === "delay") {
    const later = whole(draft.days);
    if (later === null || later < 1 || later > days.length - 1) return null;
    return { kind: "delay", target: draft.target, days: later };
  }
  const left = whole(draft.availablePct);
  if (left === null || left > 100) return null;
  if (!days.includes(draft.firstDay) || !days.includes(draft.lastDay) || draft.lastDay < draft.firstDay) return null;
  return { kind: "outage", target: draft.target, first_day: draft.firstDay, last_day: draft.lastDay, available_pct: left };
}

export interface LimitsDraft {
  /** The hubs left to trade at; every hub of the book when nothing is ruled out. */
  hubs: string[];
  books: string[];
  fixed: WholeBookFixed[];
}

/** Nothing ruled out: every hub, every book, nothing left alone. */
export function openLimits(choices: Pick<WholeBookChoicesDTO, "hubs" | "books">): LimitsDraft {
  return { hubs: [...choices.hubs], books: [...choices.books], fixed: [] };
}

/** One name in or out of a list, the list kept in the order the book offers it. */
export function toggled<T extends string>(list: readonly T[], name: T, offered: readonly T[]): T[] {
  const next = list.includes(name) ? list.filter((item) => item !== name) : [...list, name];
  return offered.filter((item) => next.includes(item));
}

/** The limits a question carries: a list is sent only when it rules something out. */
export function limitsBody(limits: LimitsDraft, choices: Pick<WholeBookChoicesDTO, "hubs" | "books">): WholeBookLimitsBody {
  return {
    hubs: limits.hubs.length === choices.hubs.length ? null : limits.hubs,
    books: limits.books.length === choices.books.length ? null : limits.books,
    fixed: limits.fixed,
  };
}

/** Whether the limits rule anything out. */
export function limitsAsk(limits: WholeBookLimitsBody): boolean {
  return limits.hubs !== null || limits.books !== null || limits.fixed.length > 0;
}

/**
 * The question, or null while there is none to ask: no change and no limit, or limits that
 * leave no book to plan. Leaving no hub to trade at is a limit (no hub trade anywhere).
 */
export function question(
  changes: readonly WholeBookChangeBody[],
  limits: LimitsDraft,
  choices: Pick<WholeBookChoicesDTO, "hubs" | "books">,
  cargoes: readonly WholeBookAddCargoBody[] = [],
): WholeBookWhatIfBody | null {
  const body = limitsBody(limits, choices);
  if (choices.books.length > 0 && limits.books.length === 0) return null;
  if (changes.length === 0 && cargoes.length === 0 && !limitsAsk(body)) return null;
  return { changes: [...changes, ...cargoes], limits: body };
}

/** How the form states a cargo's price: none given, fixed, or a hub index with a premium. */
export type PriceBasisDraft = "none" | "fixed" | "index";
/** How a hub-indexed price reads its index: a named pricing month, the month ahead, or the day ahead. */
export type PriceIndexDraft = "pricing_month" | "month_ahead" | "day_ahead";

/** A cargo to add, as the form holds it: every figure as typed, sent as typed. */
export interface CargoDraft {
  /** A terminal's id, or a hub. */
  at: string;
  sizeUnit: "mwh" | "m3";
  size: string;
  arrivalDay: string;
  /** Send-out a gas day; blank to use the rate on record. */
  rate: string;
  /** The last gas day of send-out; blank for the cargo plan's own. */
  lastDay: string;
  priceBasis: PriceBasisDraft;
  fixedPrice: string;
  index: string;
  indexProduct: PriceIndexDraft;
  /** YYYY-MM, for a pricing-month index. */
  pricingMonth: string;
  /** Premium over the index; a discount is negative. */
  premium: string;
  /** The book it would sit in; blank for none. */
  book: string;
}

export interface CargoPlaceOption {
  value: string;
  label: string;
  hub: string;
  /** The send-out rate on record (MWh a gas day), shown as the default; null where none is. */
  heldRate: number | null;
}

/** Where a cargo can be added: each terminal the book's hubs take (with its hub), then each hub. */
export function cargoPlaces(cargo: Pick<WholeBookCargoChoicesDTO, "terminals" | "hubs">): CargoPlaceOption[] {
  return [
    ...cargo.terminals.map((item) => ({ value: item.terminal, label: `${item.label} · ${item.hub}`, hub: item.hub, heldRate: item.send_out_mwh_per_day })),
    ...cargo.hubs.map((hub) => ({ value: hub, label: hub, hub, heldRate: null })),
  ];
}

/** A fresh cargo: at the first terminal, berthing on the server's default gas day, priced at that terminal's hub index. */
export function emptyCargo(cargo: Pick<WholeBookCargoChoicesDTO, "terminals" | "hubs" | "arrival_day" | "price">): CargoDraft {
  const first = cargoPlaces(cargo)[0];
  const index = first && cargo.price.indexes.includes(first.hub) ? first.hub : (cargo.price.indexes[0] ?? "");
  return {
    at: first?.value ?? "",
    sizeUnit: "m3",
    size: "",
    arrivalDay: cargo.arrival_day,
    rate: "",
    lastDay: "",
    priceBasis: "none",
    fixedPrice: "",
    index,
    indexProduct: "pricing_month",
    pricingMonth: "",
    premium: "0",
    book: "",
  };
}

const DECIMAL = /^\d{1,9}(\.\d{1,6})?$/;
const SIGNED = /^-?\d{1,6}(\.\d{1,6})?$/;
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;

function positive(text: string): number | null {
  const value = text.trim();
  if (!DECIMAL.test(value)) return null;
  const number = Number(value);
  return number > 0 ? number : null;
}

/** The price a draft states, null when it states none, or "invalid" while it is not one yet. */
export function priceTerms(draft: Pick<CargoDraft, "priceBasis" | "fixedPrice" | "index" | "indexProduct" | "pricingMonth" | "premium">): WholeBookPriceTermsBody | null | "invalid" {
  if (draft.priceBasis === "none") return null;
  if (draft.priceBasis === "fixed") {
    const price = positive(draft.fixedPrice);
    return price === null ? "invalid" : { basis: "fixed", unit: "EUR/MWh", fixed_price: price };
  }
  const premium = draft.premium.trim() === "" ? "0" : draft.premium.trim();
  if (!draft.index || !SIGNED.test(premium)) return "invalid";
  const averaging = draft.indexProduct === "pricing_month" ? "pricing_month" : draft.indexProduct === "day_ahead" ? "delivery_day" : "month_before_delivery";
  const terms: WholeBookPriceTermsBody = { basis: "index", unit: "EUR/MWh", index: { index: draft.index, product: draft.indexProduct, averaging }, premium: Number(premium) };
  if (draft.indexProduct !== "pricing_month") return terms;
  if (!MONTH.test(draft.pricingMonth.trim())) return "invalid";
  return { ...terms, pricing_month: draft.pricingMonth.trim() };
}

/**
 * The cargo a draft asks to add, or null while it is not one yet: no place, no size, a berth day
 * outside the plan, no rate where none is on record, a last day before the berth, or a price that
 * is not one. Every figure is sent as typed: the server converts and prices it.
 */
export function cargoBody(draft: CargoDraft, cargo: Pick<WholeBookCargoChoicesDTO, "terminals" | "hubs" | "days">): WholeBookAddCargoBody | null {
  const place = cargoPlaces(cargo).find((item) => item.value === draft.at);
  const size = positive(draft.size);
  if (!place || size === null || !cargo.days.includes(draft.arrivalDay)) return null;
  const body: WholeBookAddCargoBody = { kind: "add_cargo", at: draft.at, arrival_day: draft.arrivalDay };
  if (draft.sizeUnit === "m3") body.volume_m3 = size;
  else body.energy_mwh = size;
  if (draft.rate.trim()) {
    const rate = positive(draft.rate);
    if (rate === null) return null;
    body.send_out_mwh_per_day = rate;
  } else if (place.heldRate === null) {
    return null;
  }
  if (draft.lastDay) {
    if (draft.lastDay < draft.arrivalDay) return null;
    body.send_out_last_day = draft.lastDay;
  }
  const price = priceTerms(draft);
  if (price === "invalid") return null;
  if (price) body.price_terms = price;
  if (draft.book) body.book = draft.book;
  return body;
}

/** The i18n key of a change as it was applied, by its kind. */
export function appliedKey(change: Pick<WholeBookAppliedChangeDTO, "kind">): string {
  return `wholebook.whatif.applied.${change.kind}`;
}

export type Impact = "worse" | "better" | "same";

/** How the plan with what was asked stands against the plan without: by money, to the whole unit. */
export function impactKind(against: Pick<WholeBookAgainstDTO, "amount">): Impact {
  if (Math.round(Math.abs(against.amount)) === 0) return "same";
  return against.amount < 0 ? "worse" : "better";
}

/** MWh worth a word: firm gas more (or less) short, gas more (or less) with no place. */
export function movedMwh(mwh: number): number {
  return Math.abs(mwh) > 0.5 ? Math.round(mwh) : 0;
}
