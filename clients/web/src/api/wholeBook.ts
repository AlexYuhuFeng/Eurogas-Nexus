/**
 * Wire types of the whole-book plan read (`GET /api/desk/whole-book`, WB-2).
 *
 * Every figure is the stored run's own (`application/whole_book_view.py`); nothing here is
 * an order, a booking or a nomination.
 */

/** The product that priced a hub's gas day in a plan, narrowest first (server `PRICE_BASES`). */
export type WholeBookPriceBasis = "gas day" | "weekend" | "balance of month" | "month";

export type WholeBookPlanKey = "held" | "trade" | "book" | "trade_and_book";

export interface WholeBookStepDTO {
  /**
   * `book_storage` is storage on offer at an LNG terminal: `mwh_per_day` is the most held at
   * the end of any of its gas days, `price_per_mwh` the price per MWh held over one gas day.
   */
  kind: "buy" | "sell" | "book_capacity" | "book_storage";
  where: string;
  label: string | null;
  first_day: string;
  last_day: string;
  mwh_per_day: number;
  price_per_mwh: number;
  amount: number;
  /** What a hub trade's price is: the gas day's own, else the weekend's or the balance of
   * month's that delivers it, else the month's. */
  price_basis: WholeBookPriceBasis | null;
}

export interface WholeBookShortfallDTO {
  outflow_id: string;
  label: string | null;
  first_day: string;
  last_day: string;
  mwh_per_day: number;
  penalty_per_mwh: number | null;
  amount: number | null;
}

/** Gas left to the system operator's cash-out at a hub, priced: a receipt positive, a cost negative. */
export interface WholeBookImbalanceDTO {
  node: string;
  side: "long" | "short";
  first_day: string;
  last_day: string;
  mwh_per_day: number;
  price_per_mwh: number;
  amount: number;
}

export interface WholeBookUnplacedDTO {
  node: string;
  /** The LNG terminal whose storage and send-out rights the gas exceeds; null at a hub. */
  terminal: string | null;
  first_day: string;
  last_day: string;
  mwh_per_day: number;
}

/**
 * An LNG terminal's send-out on the gas days from `day` to `last_day` (the same quantity each
 * day), beside what the cargo plan has. `stock_mwh` is what the terminal holds for the firm
 * after the span's last day.
 */
export interface WholeBookSendOutDTO {
  terminal: string;
  label: string;
  day: string;
  last_day: string;
  mwh: number;
  scheduled_mwh: number;
  stock_mwh: number;
}

/** A route's flow on the gas days from `day` to `last_day` (the same quantity each day). */
export interface WholeBookFlowDTO {
  route: string;
  label: string;
  level: string;
  day: string;
  last_day: string;
  mwh: number;
  flow_charge_held: boolean;
}

/**
 * One side of a store's plan on the gas days from `day` to `last_day` (the same move each
 * day), beside what the schedule held for it. `mwh` is a day's move, `amount` the fee over
 * the span, `stock_mwh` the stock after its last day.
 */
export interface WholeBookStorageMoveDTO {
  store: string;
  label: string;
  kind: "withdraw" | "inject";
  day: string;
  last_day: string;
  mwh: number;
  scheduled_mwh: number;
  fee_per_mwh: number;
  amount: number;
  stock_mwh: number;
}

/**
 * A take the plan moves within a contract's swing on the gas days from `day` to `last_day`
 * (the same take and price each day), beside what is scheduled.
 */
export interface WholeBookTakeDTO {
  inflow: string;
  label: string;
  day: string;
  last_day: string;
  mwh: number;
  scheduled_mwh: number;
  minimum_mwh: number;
  maximum_mwh: number;
  price_per_mwh: number;
  /** What the difference to the schedule costs (negative) or saves over the span. */
  amount: number;
}

/**
 * What ending a contract early is worth against the best plan, after its fee: the plan
 * without it from `first_day` (`within_plan`), the rest of its term to `last_day` at the
 * hub's month prices (`after_plan`), less `fee`. `pays` only when `worth` is positive and no
 * more firm gas is left short. The firm's own decision, never a step of the plan.
 */
export interface WholeBookEndingDTO {
  contract: string;
  label: string;
  first_day: string;
  last_day: string;
  notice_days: number;
  mwh: number;
  fee: number;
  within_plan: number;
  after_plan: number;
  worth: number;
  short_mwh: number;
  pays: boolean;
}

/**
 * A hub and month with a paper hedge (a cash-settled swap, a hedge recorded against a cargo)
 * set against the best plan, in MWh over the plan's gas days, long positive. `exposure_mwh` is
 * what the plan trades at the hub plus its gas priced on the hub's index not published yet;
 * `open_mwh` is that with `hedged_mwh`. `over` means `excess_mwh` of hedge has no such gas
 * behind it. `close` is the paper trade that would bring the row to nothing and what trading
 * it costs. The desk's own decision, never a step of the plan.
 */
export interface WholeBookHedgeDTO {
  hub: string;
  month: string;
  first_day: string;
  last_day: string;
  traded_mwh: number;
  indexed_mwh: number;
  exposure_mwh: number;
  hedged_mwh: number;
  open_mwh: number;
  state: "matched" | "open" | "over";
  excess_mwh: number;
  close: { side: "buy" | "sell"; mwh: number; cost: number | null } | null;
  hedges: Array<{ label: string; mwh: number }>;
}

/** The limit of its own a step stands at: `mwh` is the limit; an outage carries its `label`. */
export interface WholeBookCappedDTO {
  code: "depth" | "book_volume" | "offered" | "held" | "contract_most" | "contract_least" | "rate" | "right" | "hours_left" | "mandate" | "obligation" | "outage";
  mwh: number;
  label?: string | null;
}

/**
 * A step to take now: a difference between the best plan and what the book holds or has
 * scheduled, over the gas days from `day` to `last_day`. `scheduled_mwh` is what stands for a
 * nomination and null for a new trade or booking. `worth` is what the plan loses with the
 * step left out and everything else planned again (null when not costed, or when `needed`:
 * no plan holds without it); `short_mwh` the firm gas that goes undelivered on top. `ahead`
 * marks a booking for a later gas day. `status` is the step against the plan before. `by` is
 * the cut-off the step is handed in by, where one is read and still ahead when planned.
 */
export interface WholeBookNowStepDTO {
  kind: "buy" | "sell" | "book_capacity" | "book_storage" | "flow" | "take" | "withdraw" | "inject" | "send_out";
  where: string;
  label: string;
  day: string;
  last_day: string;
  mwh: number;
  scheduled_mwh: number | null;
  minimum_mwh: number | null;
  maximum_mwh: number | null;
  price_per_mwh: number | null;
  price_basis: WholeBookPriceBasis | null;
  amount: number | null;
  capped_by: WholeBookCappedDTO | null;
  by?: { at_utc: string; key: string; name: string | null; basis: "assumption" | "held" | "calendar"; source: string } | null;
  ahead: boolean;
  costed: boolean;
  worth: number | null;
  short_mwh: number;
  needed: boolean;
  status: "new" | "changed" | "same" | null;
}

export interface WholeBookNowDTO {
  /** The gas days that have a schedule: the ones whose steps are to take now. */
  days: string[];
  steps: WholeBookNowStepDTO[];
  /** The plan's other steps on later gas days: in the whole plan, none to act on yet. */
  later: number;
}

/**
 * One onboarded counterparty's credit line against one hub sale dealt bilaterally (WB-21).
 * `room` is the Limits page's headroom, `sale` the sale's worth in the line's currency and
 * `room_after` the room once it is owed; all three in `currency`. `fits` is `null` (with
 * `sale` and `room_after`) where the sale cannot be put in the line's currency.
 */
export interface WholeBookRoomRowDTO {
  counterparty_id: string;
  counterparty: string;
  rating: string | null;
  currency: string;
  limit: number;
  room: number;
  sale: number | null;
  room_after: number | null;
  fits: boolean | null;
  /** Deals facing the counterparty that could not be valued: they are not in `room`. */
  unvalued_legs: number;
  valid_until: string | null;
}

/**
 * Who a hub sale of the plan could be dealt with bilaterally
 * (`GET /api/desk/whole-book/bilateral-room`, `application/whole_book_credit.py`). Read on
 * request for one step; never part of the plan. `access_listed` is `false` while the access
 * list names no counterparty: every credit line is then given.
 */
export interface WholeBookBilateralRoomDTO {
  amount: number;
  currency: string;
  as_of: string;
  marks_as_of: string | null;
  estimate_label: string | null;
  access_listed: boolean;
  counterparties: WholeBookRoomRowDTO[];
  left_out: { not_onboarded: number; expired: number };
}

export interface WholeBookOptionDTO {
  key: WholeBookPlanKey;
  rank: number;
  value: number;
  value_vs_best: number;
  short_mwh: number;
  unpenalised_short_mwh: number;
  unplaced_mwh: number;
  actions: WholeBookStepDTO[];
  shortfalls: WholeBookShortfallDTO[];
  unplaced: WholeBookUnplacedDTO[];
  /** Gas left to cash-out, nearest gas day first, and the MWh of it over the plan's gas days. */
  imbalances?: WholeBookImbalanceDTO[];
  imbalance_mwh?: number;
  flows: WholeBookFlowDTO[];
  storage: WholeBookStorageMoveDTO[];
  send_out: WholeBookSendOutDTO[];
  takes: WholeBookTakeDTO[];
}

export interface WholeBookRestrictionDTO {
  restriction_id: string;
  label: string;
  kind: string;
  costed: boolean;
  cost: number | null;
  short_mwh: number;
  source: string;
  message_id: string;
  version: number | null;
}

export interface WholeBookPlanDTO {
  run_id: string;
  planned_at_utc: string | null;
  age_seconds: number | null;
  trigger: { event_type: string; subject: string; more: number };
  change: "constraint" | "plan" | null;
  idle: boolean;
  /** The steps to take now; null for a plan kept before they were. */
  now: WholeBookNowDTO | null;
  /** What the best plan gains by moving takes off their schedule; null when it moves none. */
  takes_worth: { amount: number; more_delivered_mwh: number } | null;
  /** Contracts with recorded terms for ending them early, best first. */
  endings: WholeBookEndingDTO[];
  /** Hubs and months with a paper hedge, set against the best plan; absent on a plan stored before. */
  hedges?: WholeBookHedgeDTO[];
  simulated: boolean;
  currency: string;
  days: string[];
  plans: WholeBookOptionDTO[];
  restrictions: WholeBookRestrictionDTO[];
  not_priced: number;
  assumptions: string[];
  left_out: string[];
  replaced: Array<{ route: string; label: string; day: string; mwh: number }>;
  warnings: string[];
}

export interface WholeBookReadDTO {
  plan: WholeBookPlanDTO | null;
  empty: { code: "no_plan" | "not_in_scope" } | null;
}

/**
 * Wire types of the what-if on the whole book (`POST /api/desk/whole-book/what-if`, WB-10).
 *
 * The book is read as the live run reads it and planned without and with what was asked
 * (`application/whole_book_what_if.py`). Nothing is stored, told, traded, booked or nominated.
 */

/** A line of the book that can be named: `target` is what a change carries back. */
export interface WholeBookLineChoiceDTO {
  target: string;
  side: "in" | "out";
  kind: string;
  label: string;
  at: string;
  book: string;
  first_day: string;
  last_day: string;
  mwh: number;
}

export interface WholeBookRouteChoiceDTO {
  target: string;
  label: string;
  from: string;
  to: string;
  level: string;
  first_day: string;
  last_day: string;
  mwh_per_day: number;
}

export type WholeBookFixed = "trades" | "capacity" | "takes";

export interface WholeBookChoicesDTO {
  days: string[];
  lines: WholeBookLineChoiceDTO[];
  routes: WholeBookRouteChoiceDTO[];
  hubs: string[];
  books: string[];
  fixed: WholeBookFixed[];
}

/** One change to assume: a line goes, arrives gas days later, or a line or a route is out. */
export type WholeBookChangeBody =
  | { kind: "cancel"; target: string; from_day?: string }
  | { kind: "delay"; target: string; days: number }
  | { kind: "outage"; target: string; first_day: string; last_day: string; available_pct: number };

export interface WholeBookLimitsBody {
  /** The only hubs to trade at; null for every hub. */
  hubs: string[] | null;
  /** The only books whose lines are planned; null for every book. */
  books: string[] | null;
  fixed: WholeBookFixed[];
}

export interface WholeBookWhatIfBody {
  changes: WholeBookChangeBody[];
  limits: WholeBookLimitsBody;
}

/**
 * A change as it was applied. `mwh` is the gas that goes (cancel), moves (delay) or is lost
 * (outage) inside the plan's gas days; `priced` false means no price is held for the line, so
 * the money of the answer leaves it out. `ending` is what the contract's recorded terms for
 * ending it early say: a fee the answer does not count.
 */
export interface WholeBookAppliedChangeDTO {
  kind: "cancel" | "delay" | "outage";
  target: string;
  label: string;
  priced?: boolean;
  first_day?: string;
  last_day?: string;
  mwh: number;
  days?: number;
  after_plan_mwh?: number;
  available_pct?: number;
  ending?: { fee: number; notice_days: number; first_day: string };
}

export interface WholeBookLevelDTO {
  key: WholeBookPlanKey;
  value: number;
  short_mwh: number;
  unpenalised_short_mwh: number;
  unplaced_mwh: number;
  imbalance_mwh?: number;
}

/** One plan against another: money (negative is a loss), firm gas more short, gas more with no place, gas more left to cash-out. */
export interface WholeBookAgainstDTO {
  amount: number;
  short_mwh: number;
  unpenalised_short_mwh: number;
  unplaced_mwh: number;
  imbalance_mwh?: number;
}

/** The plan with what was asked, as the desk reads a plan; its steps are marked against the plan before. */
export type WholeBookWhatIfPlanDTO = Pick<
  WholeBookPlanDTO,
  "now" | "hedges" | "simulated" | "currency" | "days" | "plans" | "restrictions" | "not_priced" | "assumptions" | "left_out" | "replaced" | "warnings"
>;

export interface WholeBookWhatIfDTO {
  as_of_utc: string;
  timing: { read_ms: number; solve_ms: number };
  asked: { changes: WholeBookAppliedChangeDTO[]; limits: WholeBookLimitsBody };
  before: WholeBookLevelDTO;
  after: WholeBookLevelDTO;
  impact: WholeBookAgainstDTO;
  /** With changes and limits both: what the limits alone cost against the plan without them. */
  limits_cost: WholeBookAgainstDTO | null;
  plan: WholeBookWhatIfPlanDTO;
  /** Steps the plan before asked for that this one does not. */
  gone: WholeBookNowStepDTO[];
}

export interface WholeBookWhatIfReadDTO {
  what_if: WholeBookWhatIfDTO | null;
  choices: WholeBookChoicesDTO | null;
  empty: { code: "no_book" | "not_in_scope" } | null;
}
