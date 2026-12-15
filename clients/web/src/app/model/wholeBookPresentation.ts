/**
 * The whole-book plan and a what-if's answer, in a trader's reading order: the verdict, what
 * caps the plan, what to do now, what it leaves open, then the detail. Presentation rules only:
 * every figure is the server's (`application/whole_book_view.py`, `whole_book_what_if.py`).
 * This file sorts, groups and picks; it never adds, nets or scales a figure. Consecutive gas
 * days whose shown figures are the same are one range row (display grouping); a range keeps
 * the per-day figures it was made of and never gains a total.
 */
import type {
  WholeBookAppliedChangeDTO,
  WholeBookAttemptDTO,
  WholeBookCappedDTO,
  WholeBookHedgeDTO,
  WholeBookImbalanceDTO,
  WholeBookNowStepDTO,
  WholeBookOptionDTO,
  WholeBookPlanDTO,
  WholeBookRestrictionDTO,
  WholeBookWhatIfDTO,
} from "@/api/wholeBook";

/** MWh below which a quantity is nothing worth a word (the run's own tolerance elsewhere). */
const TRACE_MWH = 0.5;

// ---------------------------------------------------------------- gas-day ranges

/** The gas day after `day` (ISO `YYYY-MM-DD`): calendar arithmetic, not a figure. */
export function nextGasDay(day: string): string {
  const [year, month, date] = day.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, date + 1)).toISOString().slice(0, 10);
}

export interface DayRange<T> {
  first: string;
  last: string;
  /** Rows merged into this range (each one gas day or a span the server gave). */
  rows: number;
  /** The first row: every row in the range shows the same figures (those `same` compares). */
  row: T;
  /** The last row merged: a figure that is a state after a day (a tank) is read from it. */
  end: T;
}

/**
 * Rows of one or more series (a hub and side, a terminal) as ranges of consecutive gas days
 * whose shown figures (`same`) are equal. Each series is merged on its own; the ranges come
 * back nearest gas day first, then by series.
 */
export function mergeDays<T>(
  rows: readonly T[],
  pick: { first: (row: T) => string; last?: (row: T) => string; series?: (row: T) => string; same: (row: T) => string },
): DayRange<T>[] {
  const last = pick.last ?? pick.first;
  const series = pick.series ?? (() => "");
  const sorted = [...rows].sort((a, b) => series(a).localeCompare(series(b)) || pick.first(a).localeCompare(pick.first(b)));
  const out: (DayRange<T> & { key: string })[] = [];
  for (const row of sorted) {
    const prev = out[out.length - 1];
    const key = series(row);
    if (prev && prev.key === key && nextGasDay(prev.last) === pick.first(row) && pick.same(prev.row) === pick.same(row)) {
      prev.last = last(row);
      prev.rows += 1;
      prev.end = row;
    } else {
      out.push({ key, first: pick.first(row), last: last(row), rows: 1, row, end: row });
    }
  }
  return out
    .sort((a, b) => a.first.localeCompare(b.first) || a.key.localeCompare(b.key))
    .map(({ key: _key, ...range }) => range);
}

const whole = (value: number) => String(Math.round(value));
const price = (value: number) => value.toFixed(3);

/** Gas left to cash-out by hub and side; identical consecutive gas days are one range. */
export function cashOutRanges(rows: readonly WholeBookImbalanceDTO[] | undefined): DayRange<WholeBookImbalanceDTO>[] {
  return mergeDays(rows ?? [], {
    first: (row) => row.first_day,
    last: (row) => row.last_day,
    series: (row) => `${row.node}|${row.side}`,
    // A span the server already gave keeps its own amount: only single days merge.
    same: (row) => (row.first_day === row.last_day ? `${whole(row.mwh_per_day)}|${price(row.price_per_mwh)}|${whole(row.amount)}` : `span|${row.first_day}`),
  });
}

/** One gas day of an added cargo as the best plan sends it, beside what is left to cash-out at its hub that day. */
export interface CargoDay {
  day: string;
  sendOutMwh: number;
  /** What its tank holds after the gas day. */
  tankMwh: number;
  /** The server's cash-out row at the cargo's hub covering this gas day (one day or a span), if any. */
  cashOut: WholeBookImbalanceDTO | null;
}

/**
 * An added cargo's gas days: where the best plan sends it and what its tank holds after, with
 * the gas left to cash-out at its hub beside the days it covers (the server's row as it is,
 * never a share of it). Consecutive days with the same send-out and the same cash-out row, or
 * single-day rows showing the same figures, are one range; the range's tank is its last day's.
 * `rest` is what is left to cash-out on no day of the cargo (another hub, another day): it is
 * listed on its own.
 */
export function cargoDays(
  change: Pick<WholeBookAppliedChangeDTO, "planned" | "hub">,
  imbalances: readonly WholeBookImbalanceDTO[] | undefined,
): { ranges: DayRange<CargoDay>[]; rest: WholeBookImbalanceDTO[] } {
  const planned = change.planned ?? [];
  const atHub = (imbalances ?? []).filter((row) => change.hub !== undefined && row.node === change.hub);
  const covering = (day: string) => atHub.find((row) => row.first_day <= day && day <= row.last_day) ?? null;
  const used = new Set<WholeBookImbalanceDTO>();
  const rows: CargoDay[] = planned.map((row) => {
    const cashOut = covering(row.day);
    if (cashOut) used.add(cashOut);
    return { day: row.day, sendOutMwh: row.send_out_mwh, tankMwh: row.tank_mwh, cashOut };
  });
  const cashKey = (row: WholeBookImbalanceDTO | null) =>
    row === null ? "-" : row.first_day === row.last_day ? `day|${row.side}|${whole(row.mwh_per_day)}|${price(row.price_per_mwh)}|${whole(row.amount)}` : `span|${row.side}|${row.first_day}`;
  const ranges = mergeDays(rows, { first: (row) => row.day, same: (row) => `${whole(row.sendOutMwh)}|${cashKey(row.cashOut)}` });
  return { ranges, rest: (imbalances ?? []).filter((row) => !used.has(row)) };
}

// ---------------------------------------------------------------- steps to take

/** Whether a step's cut-off, as the server read it, has passed by `nowMs`. */
export function cutOffPassed(step: Pick<WholeBookNowStepDTO, "by">, nowMs: number): boolean {
  if (!step.by) return false;
  const at = Date.parse(step.by.at_utc);
  return Number.isFinite(at) && at <= nowMs;
}

export interface ActionSplit {
  /** Steps for the gas days with a schedule whose cut-off is still ahead (or none is read), soonest cut-off first. */
  now: WholeBookNowStepDTO[];
  /** Steps for those gas days whose cut-off has passed since the plan was made. */
  passed: WholeBookNowStepDTO[];
  /** Bookings the plan makes for later gas days (the server's `ahead`). */
  ahead: WholeBookNowStepDTO[];
}

/** The steps by when they are acted on, by the server's own `ahead` and cut-off fields. */
export function splitActions(steps: readonly WholeBookNowStepDTO[], nowMs: number): ActionSplit {
  const soon = steps.filter((step) => !step.ahead);
  const due = (step: WholeBookNowStepDTO) => (step.by ? Date.parse(step.by.at_utc) : Number.POSITIVE_INFINITY);
  const now = soon.filter((step) => !cutOffPassed(step, nowMs));
  // Sort is stable: steps with the same cut-off keep the server's order.
  now.sort((a, b) => due(a) - due(b));
  return { now, passed: soon.filter((step) => cutOffPassed(step, nowMs)), ahead: steps.filter((step) => step.ahead) };
}

/** A what-if's steps: those it adds or changes against the plan before, and those that stay as they are. */
export function splitChanged(steps: readonly WholeBookNowStepDTO[]): { changed: WholeBookNowStepDTO[]; stand: WholeBookNowStepDTO[] } {
  const moved = (step: WholeBookNowStepDTO) => step.status === "new" || step.status === "changed";
  return { changed: steps.filter(moved), stand: steps.filter((step) => !moved(step)) };
}

// ---------------------------------------------------------------- blockers

export type BlockerCode = WholeBookCappedDTO["code"] | "cut_off_passed" | "restriction" | "not_priced";

/** Where the desk fixes what caps the plan: a page and task of the app. */
export interface FixAt {
  page: "contracts" | "market" | "scenario";
  task: string;
  /** i18n key of the page's name. */
  labelKey: string;
}

const FIX: Partial<Record<BlockerCode, FixAt>> = {
  mandate: { page: "contracts", task: "exposure", labelKey: "wholebook.fix.limits" },
  book_volume: { page: "contracts", task: "overview", labelKey: "wholebook.fix.position" },
  depth: { page: "market", task: "curves", labelKey: "wholebook.fix.prices" },
  tradable_depth: { page: "market", task: "curves", labelKey: "wholebook.fix.prices" },
  held: { page: "market", task: "capacity", labelKey: "wholebook.fix.capacity" },
  offered: { page: "market", task: "capacity", labelKey: "wholebook.fix.capacity" },
  rate: { page: "scenario", task: "dispatch", labelKey: "wholebook.fix.storage" },
  right: { page: "market", task: "cargoes", labelKey: "wholebook.fix.cargoes" },
  contract_most: { page: "contracts", task: "resources", labelKey: "wholebook.fix.contracts" },
  contract_least: { page: "contracts", task: "resources", labelKey: "wholebook.fix.contracts" },
  obligation: { page: "contracts", task: "resources", labelKey: "wholebook.fix.contracts" },
  outage: { page: "market", task: "network", labelKey: "wholebook.fix.network" },
  restriction: { page: "market", task: "network", labelKey: "wholebook.fix.network" },
};

export function fixAt(code: BlockerCode): FixAt | null {
  return FIX[code] ?? null;
}

export interface Blocker {
  key: string;
  code: BlockerCode;
  /** An outage's or a restriction's own name; null for a limit said by its code. */
  label: string | null;
  /** Steps it caps (or whose cut-off passed); lines without a price for `not_priced`. */
  count: number;
  /** The limit in MWh when one step stands at it (the server's `capped_by.mwh`). */
  mwh: number | null;
  /** A restriction's cost to the book as the run stated it; null when not costed or not one. */
  cost: number | null;
  /** Firm gas a restriction leaves short, as the run stated it. */
  shortMwh: number;
  /** Where a restriction was read (its source and message), for the chip's hover. */
  source: string | null;
  fix: FixAt | null;
}

/** Order of the chips: what cannot be acted on any more first, then limits, outages, missing inputs. */
const BLOCKER_ORDER: readonly BlockerCode[] = ["cut_off_passed", "mandate", "outage", "restriction", "held", "offered", "right", "rate", "depth", "tradable_depth", "book_volume", "hours_left", "contract_most", "contract_least", "obligation", "not_priced"];

/** What caps the plan: limits its steps stand at, cut-offs passed, outages, inputs missing. Only what is present. */
export function blockers(
  input: { steps: readonly WholeBookNowStepDTO[]; restrictions?: readonly WholeBookRestrictionDTO[]; notPriced?: number },
  nowMs: number,
): Blocker[] {
  const found = new Map<string, Blocker>();
  const passed = input.steps.filter((step) => !step.ahead && cutOffPassed(step, nowMs)).length;
  if (passed > 0) found.set("cut_off_passed", { key: "cut_off_passed", code: "cut_off_passed", label: null, count: passed, mwh: null, cost: null, shortMwh: 0, source: null, fix: null });
  for (const step of input.steps) {
    const capped = step.capped_by;
    if (!capped) continue;
    const label = capped.code === "outage" ? (capped.label ?? null) : null;
    const key = `${capped.code}|${label ?? ""}`;
    const seen = found.get(key);
    if (seen) {
      seen.count += 1;
      seen.mwh = null;
    } else {
      found.set(key, { key, code: capped.code, label, count: 1, mwh: capped.mwh, cost: null, shortMwh: 0, source: null, fix: fixAt(capped.code) });
    }
  }
  for (const item of input.restrictions ?? []) {
    const key = `restriction|${item.restriction_id}`;
    found.set(key, { key, code: "restriction", label: item.label, count: 0, mwh: null, cost: item.costed ? item.cost : null, shortMwh: item.short_mwh > TRACE_MWH ? item.short_mwh : 0, source: [item.source, item.message_id].filter(Boolean).join(" ") || null, fix: fixAt("restriction") });
  }
  if ((input.notPriced ?? 0) > 0) found.set("not_priced", { key: "not_priced", code: "not_priced", label: null, count: input.notPriced ?? 0, mwh: null, cost: null, shortMwh: 0, source: null, fix: null });
  const rank = (code: BlockerCode) => {
    const at = BLOCKER_ORDER.indexOf(code);
    return at < 0 ? BLOCKER_ORDER.length : at;
  };
  return [...found.values()].sort((a, b) => rank(a.code) - rank(b.code));
}

// ---------------------------------------------------------------- verdicts

/** What the best plan leaves open, each in MWh as the server stated it (0 when nothing worth a word). */
export interface LeftOpen {
  shortMwh: number;
  unplacedMwh: number;
  cashOutMwh: number;
}

export function leftOpen(best: Pick<WholeBookOptionDTO, "short_mwh" | "unplaced_mwh" | "imbalance_mwh">): LeftOpen {
  const worth = (mwh: number | undefined) => ((mwh ?? 0) > TRACE_MWH ? (mwh ?? 0) : 0);
  return { shortMwh: worth(best.short_mwh), unplacedMwh: worth(best.unplaced_mwh), cashOutMwh: worth(best.imbalance_mwh) };
}

export type HeldStanding = "better" | "worse" | "same" | "none";

export interface PlanVerdict {
  idle: boolean;
  /**
   * How the best plan stands against holding the book as it is: the "held" option's own
   * `value_vs_best` (negative: holding is worth less). `none` when the best plan is holding,
   * or no held option was planned.
   */
  held: HeldStanding;
  heldVsBest: number | null;
  /** Steps to take now (cut-off ahead), and how many of those are new or changed. */
  toDo: number;
  changed: number;
  open: LeftOpen;
  tone: "ok" | "watch" | "info";
}

export function planVerdict(plan: Pick<WholeBookPlanDTO, "idle" | "now" | "plans" | "restrictions">, best: WholeBookOptionDTO, nowMs: number): PlanVerdict {
  const held = best.key === "held" ? undefined : plan.plans.find((item) => item.key === "held");
  const vs = held ? held.value_vs_best : null;
  const standing: HeldStanding = vs === null ? "none" : Math.round(vs) < 0 ? "better" : Math.round(vs) > 0 ? "worse" : "same";
  const { now } = splitActions(plan.now?.steps ?? [], nowMs);
  const open = leftOpen(best);
  const tone = open.shortMwh > 0 ? "watch" : open.unplacedMwh > 0 || open.cashOutMwh > 0 || plan.restrictions.length > 0 ? "info" : "ok";
  return { idle: plan.idle, held: standing, heldVsBest: vs, toDo: now.length, changed: splitChanged(now).changed.length, open, tone };
}

export interface WhatIfVerdict {
  impact: "worse" | "better" | "same";
  /** "impact" when the question changed the book, "limits" when it only limited the plan. */
  asked: "impact" | "limits";
  amount: number;
  /** The best plan's value before and after, as the server stated each. */
  before: number;
  after: number;
  /** MWh more (positive) or less (negative) than before, 0 when nothing worth a word. */
  shortMwh: number;
  unplacedMwh: number;
  cashOutMwh: number;
  changed: number;
  stand: number;
  tone: "ok" | "watch";
}

export function whatIfVerdict(found: Pick<WholeBookWhatIfDTO, "impact" | "asked" | "before" | "after" | "plan">): WhatIfVerdict {
  const moved = (mwh: number | undefined) => (Math.abs(mwh ?? 0) > TRACE_MWH ? (mwh ?? 0) : 0);
  const amount = found.impact.amount;
  const impact = Math.round(Math.abs(amount)) === 0 ? "same" : amount < 0 ? "worse" : "better";
  const { changed, stand } = splitChanged(found.plan.now?.steps ?? []);
  const shortMwh = moved(found.impact.short_mwh);
  const unplacedMwh = moved(found.impact.unplaced_mwh);
  const cashOutMwh = moved(found.impact.imbalance_mwh);
  return {
    impact,
    asked: found.asked.changes.length === 0 ? "limits" : "impact",
    amount,
    before: found.before.value,
    after: found.after.value,
    shortMwh,
    unplacedMwh,
    cashOutMwh,
    changed: changed.length,
    stand: stand.length,
    tone: impact === "worse" || shortMwh > 0 || unplacedMwh > 0 || cashOutMwh > 0 ? "watch" : "ok",
  };
}

// ---------------------------------------------------------------- open position

/** The open position after the plan, one row per hub and month: what needs a look first, then by hub and month. */
export function positionRows(hedges: readonly WholeBookHedgeDTO[] | undefined): WholeBookHedgeDTO[] {
  const order = { over: 0, open: 1, matched: 2 } as const;
  return [...(hedges ?? [])].sort((a, b) => order[a.state] - order[b.state] || a.hub.localeCompare(b.hub) || a.month.localeCompare(b.month));
}

// ---------------------------------------------------------------- a failed re-plan

/** The plan shown is the last good one: re-planning failed (the server's times and reason). */
export interface ReplanFailure {
  /** When the plan shown was planned (null: no plan is kept). */
  plannedAt: string | null;
  /** When the last re-plan failed. */
  failedAt: string;
  reason: string;
}

/** A failed re-plan to say beside the verdict, or null while re-plans succeed. Picks fields; computes nothing. */
export function replanFailure(read: WholeBookAttemptDTO & { planned_at_utc?: string | null }): ReplanFailure | null {
  if (read.last_attempt_status !== "failed" || !read.stale_since_utc) return null;
  return {
    plannedAt: read.planned_at_utc ?? null,
    failedAt: read.last_attempt_at_utc ?? read.stale_since_utc,
    reason: read.last_attempt_reason ?? "",
  };
}

/** What the run's time budget left unworked, as the server named it (null when nothing). */
export function notInTime(plan: Pick<WholeBookPlanDTO, "not_computed_in_time">): { steps: number; endings: string[]; takesWorth: boolean } | null {
  const late = plan.not_computed_in_time;
  if (!late) return null;
  const endings = (late.endings ?? []).map((item) => item.label || item.contract);
  const steps = late.steps ?? 0;
  if (steps === 0 && endings.length === 0 && !late.takes_worth) return null;
  return { steps, endings, takesWorth: Boolean(late.takes_worth) };
}
