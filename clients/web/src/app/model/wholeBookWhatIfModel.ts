/**
 * The what-if on the whole book (WB-10): presentation rules only. The answer is the
 * server's (`application/whole_book_what_if.py`); this file builds the question from what
 * the book offers and picks words for the answer. No figure is worked out here.
 */
import type {
  WholeBookAgainstDTO,
  WholeBookAppliedChangeDTO,
  WholeBookChangeBody,
  WholeBookChoicesDTO,
  WholeBookFixed,
  WholeBookLimitsBody,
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
export function question(changes: readonly WholeBookChangeBody[], limits: LimitsDraft, choices: Pick<WholeBookChoicesDTO, "hubs" | "books">): WholeBookWhatIfBody | null {
  const body = limitsBody(limits, choices);
  if (choices.books.length > 0 && limits.books.length === 0) return null;
  if (changes.length === 0 && !limitsAsk(body)) return null;
  return { changes: [...changes], limits: body };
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
