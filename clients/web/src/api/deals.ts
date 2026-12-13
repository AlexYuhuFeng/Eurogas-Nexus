/**
 * Wire types of deal capture (`/api/desk/deals...`): the blotter, imports, manual deals, the
 * ETRM's bookings and the open differences, the close, the daily pack. Money and volume arrive as exact decimal text
 * ("31.25", "-1860"); the screen formats them and never sums them itself.
 */

export interface DealSourceDTO {
  kind: "file" | "manual" | "phone" | "etrm";
  /** A phone trade's call reference, as the trader typed it. */
  call_reference?: string | null;
  file_name?: string | null;
  /** For a trade that took the ETRM's booking: that booking's id. */
  booking_id?: string | null;
  line?: number | null;
  entered_by?: string;
  fields?: string[];
}

export interface DealRowDTO {
  deal_key: string;
  version: number;
  versions: number;
  status: "live" | "cancelled";
  venue: string;
  venue_trade_id: string;
  leg_id: string | null;
  trade_date: string;
  trade_time_utc: string | null;
  trader: string;
  counterparty: string | null;
  cleared: boolean;
  hub: string;
  product: string;
  delivery_start: string;
  delivery_end: string;
  side: "buy" | "sell";
  volume: string;
  volume_unit: string;
  total_mwh: string;
  price: string;
  price_unit: string;
  price_currency: string;
  physical: boolean;
  instrument: string;
  fees: string | null;
  fee_currency: string | null;
  book_id: string | null;
  origin: "file" | "manual" | "phone" | "etrm";
  source: DealSourceDTO;
  /** Provisional until the ETRM books it; booked once a booking of the ETRM pairs with it. */
  booking_state: "provisional" | "booked";
  etrm_booking_id: string | null;
  booked_at_utc: string | null;
  /** A phone trade's call reference. */
  call_reference?: string | null;
  /** What the trade shows about the ETRM: provisional, an ETRM ticket made for it, or booked. */
  etrm_state?: "provisional" | "ticket_made" | "booked";
  /** The last ETRM ticket made for the trade (etrm.ticket.v1): id, when, by whom, the file. */
  ticket_id?: string | null;
  ticket_made_at_utc?: string | null;
  ticket_made_by?: string | null;
  ticket_file_name?: string | null;
  tickets_made?: number;
  recorded_at_utc: string;
  change_reason: string | null;
  superseded_at_utc?: string | null;
  entered_by?: string;
  /** How the deal counts in the position on the blotter's day, and why. */
  position_kind?: DealPositionKindDTO | null;
  /** The decision behind the trade (Nexus only; the ETRM does not hold it). */
  decision?: TradeDecisionDTO | null;
  /** Look-alike trades of the day a trader kept as different trades. */
  kept_beside?: string[];
  /** Look-alike live trades nobody kept apart: possibly the same trade twice. */
  same_as?: string[];
  /** A screen trade's fields a person assigned ("book", "trader"). */
  assigned?: string[];
}

/** A trade's link to the decision behind it: an opportunity, or a contract's hedge band. */
export interface TradeDecisionDTO {
  kind: "opportunity" | "hedge_band";
  ref: string;
  /** The decision's name in words (no figures); null when it is not visible to the caller. */
  label?: string | null;
  linked_by: string | null;
  linked_at_utc: string | null;
}

/** A decision a trade may be linked to. */
export interface TradeDecisionChoiceDTO {
  kind: "opportunity" | "hedge_band";
  ref: string;
  label: string;
}

/** A venue's trade feed as its connector reports it (none is connected in this release). */
export interface TradeFeedDTO {
  name: string;
  state: "live" | "delayed";
  last_trade_at_utc: string | null;
}

/** How trades reach the desk: the trade feeds, the watched folder, the last export file read. */
export interface TradeFeedsDTO {
  feeds: TradeFeedDTO[];
  watched_folder: boolean;
  last_file_at_utc: string | null;
}

/** Assign a trade's trader and book, link or clear its decision, or keep look-alikes apart. */
export interface AssignTradeInput {
  deal_key: string;
  trader?: string;
  book?: string;
  decision_kind?: "opportunity" | "hedge_band";
  decision_ref?: string;
  clear_decision?: boolean;
  keep_apart_from?: string[];
}

export interface AssignTradeResultDTO {
  deal_key: string;
  outcome: "assigned" | "unchanged";
  changed: string[];
  trader: string;
  book_id: string | null;
  version: number;
  decision: TradeDecisionDTO | null;
  kept_beside: string[];
  /** The ETRM ticket was made with the earlier trader or book: make it again. */
  ticket_made_before: boolean;
}

/** Physical or financial in the position: a choice by hand, the deal's flag, or the rule file. */
export interface DealPositionKindDTO {
  kind: "physical" | "financial";
  rule_kind: "physical" | "financial" | "financial_until_delivery";
  basis: "entered_by_hand" | "stated_on_deal" | "rule" | "default";
  /** The rule's name, or who chose it by hand. */
  rule: string | null;
  entered_at_utc?: string | null;
  note?: string | null;
}

export interface DealProblemDTO {
  problem_id: string;
  file_name: string;
  line: number;
  code: string;
  message: string;
  field: string | null;
  value: string | null;
  raw: string;
  book_id: string | null;
  recorded_at_utc: string;
}

export interface DealTotalDTO {
  hub: string;
  product: string;
  delivery_start: string;
  delivery_end: string;
  deals: number;
  buy_mwh: string;
  sell_mwh: string;
  net_mwh: string;
  avg_buy_price: string | null;
  avg_sell_price: string | null;
  price_unit: string | null;
}

export interface DayCloseDTO {
  book_id: string | null;
  closed_by: string;
  closed_at_utc: string;
  differences: number;
  etrm_file_name: string;
  note: string | null;
}

export interface DayStatusDTO {
  business_date: string;
  closed: boolean;
  open_books: string[];
  closes: DayCloseDTO[];
  label: string | null;
  /** Live trades of the day the ETRM has not booked yet. */
  provisional?: number;
}

export interface DealBlotterDTO {
  business_date: string;
  deals: DealRowDTO[];
  unreadable: DealProblemDTO[];
  totals: DealTotalDTO[];
  counts: { deals: number; live: number; cancelled: number; manual: number; unreadable: number; provisional?: number; phone?: number; same_twice?: number };
  choices: { traders: string[]; hubs: string[]; venues: string[]; books: string[]; decisions?: TradeDecisionChoiceDTO[] };
  status: DayStatusDTO;
  books: { book_id: string; name: string; legal_entity: string }[];
  /** How trades reach the desk (the Trades page's header). */
  feeds?: TradeFeedsDTO;
}

export interface DealBlotterFilters {
  day: string;
  trader?: string;
  hub?: string;
  venue?: string;
}

export interface DealFormatDTO {
  name: string;
  title: string;
  venue: string;
  provenance: string;
  verified: boolean;
  source_path: string;
  notes: string[];
}

export interface DealFormatsDTO {
  formats: DealFormatDTO[];
  sheet_layout: { title: string; headers: string[]; source_path: string } | null;
  /** The export contract of the ETRM ticket (etrm.ticket.v1). */
  ticket_contract?: { contract_id: string; title: string; columns: { name: string; required: boolean; description: string }[] };
  errors: string[];
}

export interface DealImportDTO {
  file_id: string;
  format: string;
  format_title: string;
  provenance: string;
  verified: boolean;
  counts: { rows: number; new: number; amended: number; cancelled: number; duplicate: number; unreadable: number };
  problems: { line: number; code: string; message: string }[];
  /** Each deal read, with what the reader assumed for its row (a price unit not stated). */
  deals?: { deal_key: string; line: number | null; outcome: string; notes?: DealReadNoteDTO[] }[];
}

/** What the reader assumed for a row: ``price_unit_assumed`` with the unit it read. */
export interface DealReadNoteDTO {
  code: string;
  value: string;
  text: string;
}

export interface ManualDealInput {
  book: string;
  deal_key?: string;
  venue?: string;
  venue_trade_id?: string;
  trade_date?: string;
  trader?: string;
  counterparty?: string;
  hub?: string;
  product?: string;
  delivery_start?: string;
  delivery_end?: string;
  side?: "buy" | "sell";
  volume?: string;
  volume_unit?: string;
  price?: string;
  price_unit?: string;
  physical?: boolean;
  instrument?: string;
  status?: "live" | "cancelled";
  /** When the trade was struck (ISO 8601); a phone trade defaults to when it is recorded. */
  trade_time?: string;
  /** "phone": a phone trade recorded once, with the ETRM's fields and the call reference. */
  source?: "hand" | "phone";
  call_reference?: string;
  /** Keep the trade beside the possible duplicate the server named. */
  keep_both?: boolean;
}

export interface ManualDealResultDTO {
  deal_key: string;
  outcome: string;
  origin: "manual" | "phone";
  entered_by_hand: string[];
  call_reference?: string | null;
  /** The trades it was kept beside after a duplicate warning. */
  kept_beside?: string[];
}

/** A pre-filled ETRM ticket (etrm.ticket.v1): a file now, the ETRM's import interface later. */
export interface EtrmTicketDTO {
  ticket_id: string;
  contract_id: string;
  channel: "file" | "connection";
  reference: string;
  file_name: string | null;
  media_type: string | null;
  /** The file's text (CSV); absent when delivered by a connection. */
  content: string | null;
  sha256: string | null;
  made_at_utc: string;
  made_by: string;
  /** A trade in it was ticketed before (made again on purpose). */
  again: boolean;
  trades: { deal_key: string; resent: boolean; tickets_made: number }[];
}

/** One field where our trade and the ETRM's booking differ. */
export interface BookingFieldDTO {
  field: "status" | "book" | "side" | "hub" | "period" | "volume" | "price" | "counterparty";
  ours: string | null;
  etrm: string | null;
  unit: string | null;
}

/** An open difference: fields differ, a trade the ETRM has not booked, or a booking only the ETRM has. */
export interface OpenDifferenceDTO {
  id: string;
  kind: "field_differs" | "not_booked" | "etrm_only";
  deal_key: string | null;
  etrm_booking_id: string | null;
  hub: string | null;
  product: string | null;
  book_id: string | null;
  matched_by: "taken" | "nexus_id" | "venue_reference" | null;
  fields: BookingFieldDTO[];
  trade: Record<string, unknown> | null;
  booking: Record<string, unknown> | null;
  /** The ETRM's booking can be taken (not for a trade the ETRM has not booked). */
  can_take: boolean;
}

/** The last read of the ETRM's bookings for a day. */
export interface EtrmBookingsReadDTO {
  file_name: string;
  read_at_utc: string;
  bookings: number;
  cancelled: number;
}

export interface EtrmBookingsDTO {
  business_date: string;
  read: EtrmBookingsReadDTO | null;
  differences: OpenDifferenceDTO[];
  counts: Record<string, number>;
  trades: number;
  booked: number;
  provisional: number;
  status: DayStatusDTO;
}

export interface EtrmBookingsImportDTO {
  file_name: string;
  import: {
    contract_id: string;
    rows: number;
    accepted: number;
    created: number;
    updated: number;
    unchanged: number;
    removed: number;
    refused: { line: number; reason_code: string; message: string; key?: string | null }[];
    file_refused: string | null;
    committed: boolean;
  };
  days: string[];
}

export interface TakeBookingResultDTO {
  difference_id: string;
  kind: "field_differs" | "etrm_only";
  deal_key: string;
  etrm_booking_id: string;
  outcome: string;
  taken_by: string;
  taken_at_utc: string;
}

/** The close reads the stored bookings; a note is required while differences are open. */
export interface CloseDayInput {
  day: string;
  note?: string;
}

export interface CloseDayResultDTO {
  business_date: string;
  closed_by: string;
  closed_at_utc: string;
  differences: number;
  provisional: number;
}

export interface DealPnlRowDTO {
  book_id: string;
  trader: string;
  hub: string;
  currency: string;
  day: string;
  mtd: string;
  ytd: string;
  fees: string;
}

export interface DealPnlDTO {
  business_date: string;
  by_trader_hub: DealPnlRowDTO[];
  totals: { currency: string; day: string; mtd: string; ytd: string }[];
  not_valued: { deal_key: string; hub: string; product: string; reason: string | null }[];
  simulated_marks: boolean;
  method: string;
  status: DayStatusDTO;
}

export interface PackScheduleInput {
  enabled: boolean;
  at_local: string;
  timezone: string;
  weekdays: number[];
  kinds: string[];
  languages: string[];
}

export interface PackScheduleDTO extends PackScheduleInput {
  last_slot?: string | null;
  updated_by?: string | null;
  recipients?: Record<string, number>;
}
