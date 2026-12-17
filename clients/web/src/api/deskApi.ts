/** The desk's reads and actions (`/desk/...`): the day board, books, trades and the plan. */

import type {
  WholeBookAddCargoBody,
  WholeBookBilateralRoomDTO,
  WholeBookReadDTO,
  WholeBookWhatIfBody,
  WholeBookWhatIfReadDTO,
} from "./wholeBook";
import type {
  AssignTradeInput,
  AssignTradeResultDTO,
  CloseDayInput,
  CloseDayResultDTO,
  DealBlotterDTO,
  DealBlotterFilters,
  DealFormatsDTO,
  DealImportDTO,
  DealPnlDTO,
  DealRowDTO,
  EtrmBookingsDTO,
  EtrmBookingsImportDTO,
  EtrmTicketDTO,
  ManualDealInput,
  ManualDealResultDTO,
  PackScheduleDTO,
  PackScheduleInput,
  TakeBookingResultDTO,
} from "./deals";
import type {
  RegasCaseAnswerDTO,
  RegasCaseBody,
  RegasCaseDTO,
  RegasCasesDTO,
  RegasSnapshotDTO,
  RegasWhatIfDTO,
} from "./regasAuction";
import type {
  ApiRequestOptions,
  DeskTodayDTO,
  GasDayReconciliationDTO,
  GasDayReconciliationFilters,
  OperationsTimelineDTO,
} from "./types/index";
import type { ApiTransport } from "./client";
import { reconciliationParams, dealBlotterParams } from "./requestParams";

export const createDeskApi = ({
  get,
  post,
  put,
  postRead,
  postFile,
  downloadReport,
}: ApiTransport) => ({
  deskToday: (options?: ApiRequestOptions) => get<DeskTodayDTO>("/desk/today", undefined, options),
  /** Record a gas-day step's status by hand (labelled and audited; nothing is nominated). */
  recordGasDayStatus: (body: { gas_day: string; line_ref: string; step: string; status: string; quantity_mwh?: number | null; note?: string | null }) =>
    post<{ event_id: string; status: string; origin: string; recorded_by: string; recorded_at_utc: string }>("/desk/gas-day/status", body),
  /** Several lines' statuses in one write (an instruction sheet's reviewed lines): each line
   *  recorded, unchanged or refused with its reason; nothing is nominated or sent. */
  recordGasDayStatusBatch: (lines: { gas_day: string; line_ref: string; step: string; status: string; quantity_mwh?: number | null; note?: string | null }[]) =>
    post<{
      lines: { line_ref: string | null; step: string | null; outcome: "recorded" | "unchanged" | "refused"; code?: string; message?: string | null; status?: string }[];
      recorded: number;
      unchanged: number;
      refused: number;
    }>("/desk/gas-day/status/batch", { lines }),
  /** Why the gas day's trades, confirmations and nominations disagree (SCHED-1; read only). */
  gasDayReconciliation: (gasDay: string, filters: GasDayReconciliationFilters = {}, options?: ApiRequestOptions) =>
    get<GasDayReconciliationDTO>(`/desk/gas-day/${encodeURIComponent(gasDay)}/reconciliation`, reconciliationParams(filters), options),
  /** The whole-book plan in force (WB-2): the latest stored run's ranked options. A read. */
  wholeBookPlan: (options?: ApiRequestOptions) => get<WholeBookReadDTO>("/desk/whole-book", undefined, options),
  /** A what-if on the whole book (WB-10): read-only; an empty body returns what can be asked. */
  wholeBookWhatIf: (body: WholeBookWhatIfBody | Record<string, never>, options?: ApiRequestOptions) =>
    postRead<WholeBookWhatIfReadDTO>("/desk/whole-book/what-if", body, options),
  /** The whole book planned with cargoes that are not in it added (WB-10 `add_cargo`): read-only, nothing kept. */
  wholeBookAddCargo: (cargoes: readonly WholeBookAddCargoBody[], options?: ApiRequestOptions) =>
    postRead<WholeBookWhatIfReadDTO>("/desk/whole-book/what-if", { changes: [...cargoes], limits: { hubs: null, books: null, fixed: [] } }, options),
  /** Who a hub sale of the plan could be dealt with bilaterally, with the room on each credit line (WB-21; read only). */
  wholeBookBilateralRoom: (amount: number, currency: string, options?: ApiRequestOptions) =>
    get<WholeBookBilateralRoomDTO>("/desk/whole-book/bilateral-room", { amount: String(amount), currency }, options),
  /** Operations: every flow per hub and gas day from today's, with its recorded status (read only). */
  operationsTimeline: (days = 8, options?: ApiRequestOptions) =>
    get<OperationsTimelineDTO>("/desk/operations/timeline", { days: String(days) }, options),
  /** The same reconciliation as CSV, one row per break (the export decision applies). */
  downloadGasDayReconciliation: (gasDay: string, filters: GasDayReconciliationFilters = {}) =>
    downloadReport(`/desk/gas-day/${encodeURIComponent(gasDay)}/reconciliation`, reconciliationParams(filters), "csv"),
  // Deal capture (SMALL_DESK_PLAN steps 1-2): the blotter, imports, the ETRM entry sheet,
  // the ETRM's bookings, the open differences and the close, and the daily pack. Types in ./deals.ts.
  dealBlotter: (filters: DealBlotterFilters, options?: ApiRequestOptions) =>
    get<DealBlotterDTO>("/desk/deals", dealBlotterParams(filters), options),
  dealFormats: (options?: ApiRequestOptions) => get<DealFormatsDTO>("/desk/deals/formats", undefined, options),
  dealHistory: (dealKey: string, options?: ApiRequestOptions) =>
    get<DealRowDTO[]>("/desk/deals/history", { deal_key: dealKey }, options),
  dealPnl: (day: string, options?: ApiRequestOptions) => get<DealPnlDTO>("/desk/deals/pnl", { day }, options),
  importDeals: (file: File, bookId: string, format?: string) =>
    postFile<DealImportDTO>("/desk/deals/import", file, { book_id: bookId, file_name: file.name, ...(format ? { format } : {}) }),
  enterManualDeal: (body: ManualDealInput) => post<ManualDealResultDTO>("/desk/deals/manual", body),
  /** Make the pre-filled ETRM ticket (etrm.ticket.v1) for provisional phone trades; `again` for a trade ticketed before. */
  makeEtrmTicket: (dealKeys: string[], again = false) =>
    post<EtrmTicketDTO>("/desk/deals/etrm-ticket", { deal_keys: dealKeys, again }),
  /** Assign a trade's trader and book, link or clear its decision, or keep look-alikes apart (audited). */
  assignTrade: (body: AssignTradeInput) => post<AssignTradeResultDTO>("/desk/deals/assign", body),
  /** Count a captured deal as physical or financial by hand (null: the rule file decides). */
  setDealPositionKind: (dealKey: string, kind: "physical" | "financial" | null, note?: string) =>
    post<{ deal_key: string; kind: string | null; entered_by: string }>("/desk/deals/position-kind", { deal_key: dealKey, kind, note }),
  resolveDealProblem: (problemId: string, note: string) =>
    post<{ problem_id: string }>(`/desk/deals/problems/${encodeURIComponent(problemId)}/resolve`, { note }),
  /** The ETRM's bookings for a day: the last read and the open differences, nothing else. */
  etrmBookings: (day: string, options?: ApiRequestOptions) =>
    get<EtrmBookingsDTO>("/desk/deals/etrm-bookings", { day }, options),
  /** Read the ETRM's bookings export (etrm.bookings.v1); each booking is stored by its id. */
  readEtrmBookings: (file: File) =>
    postFile<EtrmBookingsImportDTO>("/desk/deals/etrm-bookings", file, { file_name: file.name }),
  /** Take the ETRM's booking for one open difference (governed, audited). */
  takeEtrmBooking: (day: string, differenceId: string) =>
    post<TakeBookingResultDTO>("/desk/deals/etrm-bookings/take", { day, difference_id: differenceId }),
  closeDealDay: (body: CloseDayInput) => post<CloseDayResultDTO>("/desk/deals/close", body),
  sendDailyPack: (body: { day: string; kinds: string[]; languages: string[] }) =>
    post<{ queued: { pack_id: string; kind: string; language: string; warnings: string[] }[] }>("/desk/deals/pack/send", body),
  dailyPackSchedule: (options?: ApiRequestOptions) => get<PackScheduleDTO>("/desk/deals/pack-schedule", undefined, options),
  saveDailyPackSchedule: (body: PackScheduleInput) => put<PackScheduleDTO>("/desk/deals/pack-schedule", body),
  /** The ETRM entry sheet (`format` csv or xlsx) and the daily pack (pdf or xlsx) as files. */
  downloadEtrmSheet: (day: string, format: "csv" | "xlsx") => downloadReport("/desk/deals/etrm-sheet", { day }, format),
  downloadDailyPack: (day: string, kind: "management" | "risk", language: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    downloadReport("/desk/deals/pack", { day, kind, language }, format),
  downloadDealBlotter: (filters: DealBlotterFilters) => downloadReport("/desk/deals", dealBlotterParams(filters), "csv"),
  // The regas auction desk (Desk → Cargoes → Regas auctions): cases, the live answer, snapshots,
  // close, a read-only what-if and the case report. Types in ./regasAuction.ts. Nothing bids.
  regasAuctions: (options?: ApiRequestOptions) => get<RegasCasesDTO>("/desk/regas-auctions", undefined, options),
  regasAuction: (caseId: string, options?: ApiRequestOptions) =>
    get<RegasCaseAnswerDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}`, undefined, options),
  openRegasAuction: (body: RegasCaseBody) => post<RegasCaseDTO>("/desk/regas-auctions", body),
  saveRegasAuction: (caseId: string, body: RegasCaseBody) =>
    put<RegasCaseDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}`, body),
  regasAuctionSnapshots: (caseId: string, options?: ApiRequestOptions) =>
    get<{ snapshots: RegasSnapshotDTO[] }>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/snapshots`, undefined, options),
  saveRegasSnapshot: (caseId: string, note: string) =>
    post<RegasSnapshotDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/snapshots`, { note }),
  closeRegasAuction: (caseId: string, outcome: "won" | "lost" | "lapsed", note: string) =>
    post<RegasCaseDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/close`, { outcome, note }),
  regasAuctionWhatIf: (caseId: string, options?: ApiRequestOptions) =>
    get<RegasWhatIfDTO>(`/desk/regas-auctions/${encodeURIComponent(caseId)}/what-if`, undefined, options),
  downloadRegasReport: (caseId: string, language: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    downloadReport(`/desk/regas-auctions/${encodeURIComponent(caseId)}/report`, { language }, format),
  /** The cargo owner's account under an agency contract (PDF or XLSX); nothing is sent. */
  downloadRegasOwnerStatement: (caseId: string, language: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    downloadReport(`/desk/regas-auctions/${encodeURIComponent(caseId)}/owner-statement`, { language }, format),
});
