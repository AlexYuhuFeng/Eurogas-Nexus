/** Market and fundamentals reads: prices, quotes, capacity, tariffs, storage, flows, news, publications, sources, projections and the reference network. */

import { normalizeSourcesResponse } from "./sourceNormalization";
import type {
  FxForwardDTO,
  InstrumentCatalogueDTO,
  NormaliseRequestDTO,
  NormaliseResponseDTO,
} from "./comparablePrices";
import type { PromptMarketDTO } from "./promptMarket";
import type {
  ApiMeta,
  ApiRequestOptions,
  ApiResponse,
  CapacityBookingDTO,
  CapacityCostDTO,
  CapacityNoticeDTO,
  CapacityObsDTO,
  EdgeDTO,
  FacilityDTO,
  FirmMarkDTO,
  FlowObsDTO,
  ForwardBalanceDTO,
  ForwardBalanceQuery,
  FundamentalsFlowsDTO,
  FundamentalsLngDTO,
  FundamentalsStorageDTO,
  FxRateDTO,
  GasForPowerDayDTO,
  GovernedSaveDTO,
  IntradayOpportunityDTO,
  MarketContextProjectionDTO,
  MarketContextQuery,
  MarketHubDTO,
  MarketObsDTO,
  MarketQuoteBarDTO,
  MarketQuoteBarsMeta,
  MarketQuotesMeta,
  MarketQuoteDTO,
  MarketSpreadDTO,
  NewsFilterInput,
  NewsItemDTO,
  NewsItemDetailDTO,
  NewsNoteDTO,
  NewsSourceDTO,
  NodeDTO,
  NormalizedMarketObsDTO,
  NweBalanceDTO,
  OutageEventDTO,
  PortfolioSnapshotProjectionDTO,
  PortfolioSnapshotQuery,
  PriceConversionDTO,
  PublicationCalendarItemDTO,
  PublisherConsentDTO,
  ResolvedRateDTO,
  ReviewContextProjectionDTO,
  ReviewContextQuery,
  SourceApprovalResultDTO,
  SourcePrecedenceDTO,
  SourceSystemWire,
  StorageObsDTO,
  StorageTrajectoryDTO,
  SupplyCorridorsDTO,
  TariffBookDTO,
  TariffPublisherDTO,
  TariffYearDTO,
  TsoAccessPointDTO,
  WatchedPublicationDTO,
} from "./types/index";
import type { ApiTransport } from "./client";
import {
  definedQuery,
  newsParams,
  REFERENCE_NETWORK_READ_LIMIT,
  MARKET_QUOTE_PAGE_SIZE,
  MARKET_QUOTE_PAGES,
  HISTORY_PAGE_SIZE,
  HISTORY_PAGES,
  QUOTE_HISTORY_PAGE_SIZE,
  QUOTE_HISTORY_PAGES,
} from "./requestParams";

export const createMarketApi = ({
  get,
  post,
  put,
  postRead,
  deleteWithBody,
}: ApiTransport) => ({
  nodes: (params?: { country?: string; node_type?: string }, options?: ApiRequestOptions) =>
    get<NodeDTO[]>("/reference-network/nodes", {
      limit: REFERENCE_NETWORK_READ_LIMIT,
      ...params,
    }, options),
  supplyCorridors: (options?: ApiRequestOptions) =>
    get<SupplyCorridorsDTO>("/reference-network/supply-corridors", {}, options),
  edges: (params?: { from_node_id?: string; to_node_id?: string }, options?: ApiRequestOptions) =>
    get<EdgeDTO[]>("/reference-network/edges", {
      limit: REFERENCE_NETWORK_READ_LIMIT,
      ...params,
    }, options),
  facilities: (params?: { facility_type?: string; country?: string }) =>
    get<FacilityDTO[]>("/reference-network/facilities", {
      limit: REFERENCE_NETWORK_READ_LIMIT,
      ...params,
    }),
  marketHubs: () => get<MarketHubDTO[]>("/reference-network/market-hubs", {
    limit: REFERENCE_NETWORK_READ_LIMIT,
  }),
  tsoAccess: (params?: {
    point_id?: string; country?: string; operator_key?: string; direction?: string;
  }, options?: ApiRequestOptions) => get<TsoAccessPointDTO[]>("/reference-network/tso-access", {
    limit: REFERENCE_NETWORK_READ_LIMIT,
    ...params,
  }, options),
  sources: (options?: ApiRequestOptions) => get<SourceSystemWire[]>("/sources", undefined, options).then(normalizeSourcesResponse),
  /**
   * One page of observations, newest first (`meta.continuation` says whether more follow and
   * carries the cursor). The read is paged by range: ask for the range you need.
   */
  marketObservations: (range: { from_utc: string; to_utc?: string; product?: string; cursor?: string; limit?: number }) =>
    get<MarketObsDTO[]>("/market/observations", {
      from_utc: range.from_utc,
      ...(range.to_utc ? { to_utc: range.to_utc } : {}),
      ...(range.product ? { product: range.product } : {}),
      ...(range.cursor ? { cursor: range.cursor } : {}),
      ...(range.limit ? { limit: String(range.limit) } : {}),
    }),
  /**
   * One product's observations over a window, newest first, following `meta.continuation` for up
   * to `HISTORY_PAGES` pages. A page holds the newest `limit` rows, so one page alone answers
   * only the last days of a product that ticks densely and a "1 year" chart drawn from it holds
   * a few days at its right edge; a walk that stops at the page cap says so (`complete: false`)
   * and the chart says where its history starts instead of passing for a year.
   */
  marketObservationHistory: async (
    range: { from_utc: string; to_utc?: string; product: string },
    options?: ApiRequestOptions,
  ): Promise<{ rows: MarketObsDTO[]; complete: boolean }> => {
    const limit = String(HISTORY_PAGE_SIZE);
    const query = { from_utc: range.from_utc, product: range.product, limit, ...(range.to_utc ? { to_utc: range.to_utc } : {}) };
    let page = await get<MarketObsDTO[], MarketQuotesMeta>("/market/observations", query, options);
    const rows = [...page.data];
    for (let read = 1; read < HISTORY_PAGES && page.meta?.continuation?.has_more && page.meta.continuation.cursor; read += 1) {
      page = await get<MarketObsDTO[], MarketQuotesMeta>("/market/observations", { ...query, cursor: page.meta.continuation.cursor }, options);
      rows.push(...page.data);
    }
    return { rows, complete: !page.meta?.continuation?.has_more };
  },
  /**
   * The quotes the server holds for one hub and product since `from_utc` (a gas day's start): raw
   * rows, newest first, not the newest of each series. Follows `meta.continuation` up to
   * `QUOTE_HISTORY_PAGES` pages; a walk that stops there says so (`complete: false`).
   */
  marketQuoteHistory: async (
    range: { hub: string; product: string; from_utc: string },
    options?: ApiRequestOptions,
  ): Promise<{ rows: MarketQuoteDTO[]; complete: boolean }> => {
    const query = { hub: range.hub, product: range.product, from_utc: range.from_utc, limit: String(QUOTE_HISTORY_PAGE_SIZE) };
    let page = await get<MarketQuoteDTO[], MarketQuotesMeta>("/market/quotes", query, options);
    const rows = [...page.data];
    for (let read = 1; read < QUOTE_HISTORY_PAGES && page.meta?.continuation?.has_more && page.meta.continuation.cursor; read += 1) {
      page = await get<MarketQuoteDTO[], MarketQuotesMeta>("/market/quotes", { ...query, cursor: page.meta.continuation.cursor }, options);
      rows.push(...page.data);
    }
    return { rows, complete: !page.meta?.continuation?.has_more };
  },
  normalizedMarketObservations: (options?: ApiRequestOptions, limit = 500) =>
    get<NormalizedMarketObsDTO[]>("/market/normalized", { limit: String(limit) }, options),
  marketSpreads: (options?: ApiRequestOptions) => get<MarketSpreadDTO[]>("/market/spreads", undefined, options),
  /**
   * Architecture V2 market projection: one coherent read model (observations,
   * normalized quotes, quotes, opportunities, spreads, monitoring, data sources)
   * on a single as-of and time basis, so the client stops joining several
   * endpoints with mixed timestamps.
   *
   * Query names are translated to the route's snake_case parameters here: a
   * camelCase parameter the route does not declare would be ignored silently,
   * which would drop a caller's filter without any error.
   */
  marketContext: (query?: MarketContextQuery, options?: ApiRequestOptions) => {
    const params: Record<string, string> = {};
    if (query?.gasDay) params.gas_day = query.gasDay;
    if (query?.product) params.delivery_product = query.product;
    if (query?.hub) params.hub = query.hub;
    return get<MarketContextProjectionDTO>("/projections/market-context", params, options);
  },
  /**
   * Architecture V2 portfolio projection: one coherent read model (summary, screen
   * orders, PnL snapshots, upstream contracts, resource-pool follow-up, data
   * sources) on a single as-of, replacing the client's join of
   * `/portfolio/live-summary`, `/portfolio/screen-orders` and
   * `/portfolio/pnl-snapshots`.
   *
   * `GET /portfolio/live-summary` is deliberately not declared here any more. The
   * projection's `summary` slice is the same `summarize_portfolio` result - narrowed by the
   * caller's entitlement, which the route does not do - on one as-of with the orders it
   * summarises. A second client read would answer the same question from a different instant,
   * so the route stays for the SDK and the CLI while the client has exactly one answer.
   */
  portfolioSnapshot: (query?: PortfolioSnapshotQuery, options?: ApiRequestOptions) => {
    const params: Record<string, string> = {};
    if (query?.gasDay) params.gas_day = query.gasDay;
    if (query?.portfolioId) params.portfolio_id = query.portfolioId;
    if (query?.product) params.delivery_product = query.product;
    if (query?.hub) params.hub = query.hub;
    if (query?.orderLimit !== undefined) params.order_limit = String(query.orderLimit);
    if (query?.snapshotLimit !== undefined) params.snapshot_limit = String(query.snapshotLimit);
    if (query?.contractLimit !== undefined) params.contract_limit = String(query.contractLimit);
    return get<PortfolioSnapshotProjectionDTO>(
      "/projections/portfolio-snapshot",
      params,
      options,
    );
  },
  /**
   * Architecture V2 review projection: the decisions, their resolved evidence and the
   * monitoring posture on one as-of. The review surface reads it when it opens rather
   * than putting evidence resolution on every workspace load.
   */
  reviewContext: (query?: ReviewContextQuery, options?: ApiRequestOptions) => {
    const params: Record<string, string> = {};
    if (query?.entityType) params.entity_type = query.entityType;
    if (query?.entityId) params.entity_id = query.entityId;
    if (query?.gasDay) params.gas_day = query.gasDay;
    if (query?.product) params.delivery_product = query.product;
    if (query?.hub) params.hub = query.hub;
    if (query?.decisionLimit !== undefined) params.decision_limit = String(query.decisionLimit);
    if (query?.evidenceLimit !== undefined) params.evidence_limit = String(query.evidenceLimit);
    return get<ReviewContextProjectionDTO>("/projections/review-context", params, options);
  },
  /**
   * The board's quotes: the newest quote of each series (hub, product, delivery window, source)
   * of the last days, not the newest raw rows - a hub that ticks densely fills a raw page and
   * crowds every other hub off the board. Follows `meta.continuation` for up to
   * `MARKET_QUOTE_PAGES` pages; a walk that stops there says so in the returned
   * `meta.continuation` (`has_more`) rather than passing for complete.
   */
  marketQuotes: async (options?: ApiRequestOptions): Promise<ApiResponse<MarketQuoteDTO[], MarketQuotesMeta>> => {
    let page = await get<MarketQuoteDTO[], MarketQuotesMeta>(
      "/market/quotes",
      { limit: String(MARKET_QUOTE_PAGE_SIZE), latest_per_series: "true" },
      options,
    );
    const rows = [...page.data];
    for (let read = 1; read < MARKET_QUOTE_PAGES && page.meta.continuation?.has_more && page.meta.continuation.cursor; read += 1) {
      const next = await get<MarketQuoteDTO[], MarketQuotesMeta>(
        "/market/quotes",
        { limit: String(MARKET_QUOTE_PAGE_SIZE), latest_per_series: "true", cursor: page.meta.continuation.cursor },
        options,
      );
      rows.push(...next.data);
      page = { data: rows, meta: { ...page.meta, continuation: next.meta.continuation } };
    }
    return { data: rows, meta: page.meta };
  },
  quoteBars: (
    params: { hub?: string; product?: string; limit?: number; from_utc?: string; to_utc?: string } = {},
    options?: ApiRequestOptions,
  ) =>
    get<MarketQuoteBarDTO[], MarketQuoteBarsMeta>(
      "/market/quotes/bars",
      {
        ...(params.hub ? { hub: params.hub } : {}),
        ...(params.product ? { product: params.product } : {}),
        ...(params.limit !== undefined ? { limit: String(params.limit) } : {}),
        ...(params.from_utc ? { from_utc: params.from_utc } : {}),
        ...(params.to_utc ? { to_utc: params.to_utc } : {}),
      },
      options,
    ),
  intradayOpportunities: (options?: ApiRequestOptions) =>
    get<IntradayOpportunityDTO[]>("/market/opportunities", { limit: "100" }, options),
  flowObservations: (options?: ApiRequestOptions) => get<FlowObsDTO[]>("/physical/flows", undefined, options),
  capacityObservations: (options?: ApiRequestOptions) => get<CapacityObsDTO[]>("/physical/capacity", undefined, options),
  storageObservations: (options?: ApiRequestOptions) => get<StorageObsDTO[]>("/storage/observations", undefined, options),
  /**
   * Backend price conversion with a named FX fix: ECB (default), WMR (WM/Reuters) or BFIX
   * (Bloomberg). Licensed fixes answer only for principals holding that data scope.
   */
  priceConversion: (
    value: number,
    fromUnit: string,
    fxSource: string = "ECB",
    options?: ApiRequestOptions,
  ) =>
    get<PriceConversionDTO>(
      "/market/price-conversion",
      { value: String(value), from_unit: fromUnit, fx_source: fxSource },
      options,
    ),
  interestRates: (benchmark?: string, options?: ApiRequestOptions) =>
    get<{ benchmarks: Record<string, { label: string; day_count: string; attribution: string }>; fixings: unknown[] }>(
      "/market/interest-rates",
      benchmark ? { benchmark } : undefined,
      options,
    ),
  storageTargetTrajectory: (code: string, options?: ApiRequestOptions) =>
    get<StorageTrajectoryDTO | null>("/storage/target-trajectory", { code }, options),
  /** The last ten days of fixings (the latest per pair is what the screens show); the read is
   * paged by range, so the whole history is never fetched. */
  fxRates: (options?: ApiRequestOptions) =>
    get<FxRateDTO[]>(
      "/market/fx",
      // A whole UTC day, so the address (and its conditional-read cache) holds for the day.
      { from_utc: `${new Date(Date.now() - 10 * 86_400_000).toISOString().slice(0, 10)}T00:00:00Z` },
      options,
    ),
  firmMarks: (options?: ApiRequestOptions) =>
    get<{ marks: FirmMarkDTO[]; statement: string }>("/market/firm-marks", undefined, options),
  putFirmMarks: (marks: { hub: string; period: string; value: number; unit: string; note?: string }[]) =>
    put<{ marks: FirmMarkDTO[] } & GovernedSaveDTO>("/market/firm-marks", { marks }),
  fundamentalsForwardBalance: (query: ForwardBalanceQuery = {}, options?: ApiRequestOptions) =>
    get<ForwardBalanceDTO>(
      "/fundamentals/forward-balance",
      Object.fromEntries(Object.entries(query).filter(([, v]) => v !== undefined && v !== null && v !== "" && v !== 0 && v !== false).map(([k, v]) => [k, String(v)])),
      options,
    ),
  fundamentalsFlows: (season: string[] = [], options?: ApiRequestOptions) =>
    get<FundamentalsFlowsDTO>("/fundamentals/flows", season.length ? { season: season.join(",") } : undefined, options),
  nweBalanceHistory: (historyDays: number, options?: ApiRequestOptions) =>
    get<NweBalanceDTO>("/market/nwe-balance", { days: "1", history_days: String(historyDays) }, options),
  fundamentalsLng: (season: string[] = [], options?: ApiRequestOptions) =>
    get<FundamentalsLngDTO>("/fundamentals/lng", season.length ? { season: season.join(",") } : undefined, options),
  fundamentalsStorage: (
    query: { region?: "eu" | "nwe"; season?: string[]; focus?: string[] } = {},
    options?: ApiRequestOptions,
  ) =>
    get<FundamentalsStorageDTO>(
      "/fundamentals/storage",
      {
        region: query.region ?? "eu",
        ...(query.season?.length ? { season: query.season.join(",") } : {}),
        ...(query.focus?.length ? { focus: query.focus.join(",") } : {}),
      },
      options,
    ),
  nweBalance: (days = 14, options?: ApiRequestOptions) =>
    get<NweBalanceDTO>("/market/nwe-balance", { days: String(days) }, options),
  gasForPower: (zone = "DE_LU", days = 14, options?: ApiRequestOptions) =>
    get<GasForPowerDayDTO[]>("/market/gas-for-power", { zone, days: String(days) }, options),
  outages: (horizonDays = 90, options?: ApiRequestOptions, view: { grouped?: boolean; endedDays?: number } = {}) =>
    get<OutageEventDTO[]>(
      "/physical/outages",
      {
        horizon_days: String(horizonDays),
        ...(view.grouped ? { grouped: "true" } : {}),
        ...(view.endedDays ? { ended_days: String(view.endedDays) } : {}),
      },
      options,
    ),
  /** TAR-1: public tariffs in force (or as known at as_of), or one tariff's versions (history). */
  tariffBook: (
    query?: { facility?: string; key?: string; publisher?: string; status?: string; history?: boolean; as_of?: string },
    options?: ApiRequestOptions,
  ) =>
    get<TariffBookDTO>(
      "/tariffs",
      query
        ? Object.fromEntries(
            Object.entries(query)
              .filter(([, value]) => value !== undefined && value !== "")
              .map(([key, value]) => [key, String(value)]),
          )
        : undefined,
      options,
    ),
  /** TAR-2: one facility's tariffs by tariff year, the indicative and final versions side by side. */
  tariffYears: (
    query: { facility: string; direction?: string; product?: string; as_of?: string },
    options?: ApiRequestOptions,
  ) =>
    get<{ facility_id: string; as_of: string | null; years: TariffYearDTO[] }>(
      "/tariffs/years",
      definedQuery(query),
      options,
    ),
  /** TAR-2: capacity the firm holds (imported bookings in the caller's books), as of an instant. */
  capacityBookings: (query?: { kind?: string; facility?: string; as_of?: string }, options?: ApiRequestOptions) =>
    get<{ rows: CapacityBookingDTO[]; as_of: string | null }>("/capacity/bookings", definedQuery(query ?? {}), options),
  /** TAR-2: a capacity requirement priced contracted first, then the public tariff, else not held. */
  capacityCost: (
    query: {
      kind: "pipeline" | "terminal";
      facility: string;
      direction?: string;
      first?: string;
      last?: string;
      mwh_per_day?: number;
      product?: string;
      premium?: number;
      arrival?: string;
      cargo_mwh?: number;
      as_of?: string;
    },
    options?: ApiRequestOptions,
  ) => get<CapacityCostDTO>("/capacity/cost", definedQuery(query), options),
  /** TAR-2: an FX rate resolved through the firm's source order, every tier listed. */
  fxRate: (query: { from: string; to: string; as_of?: string; context?: string }, options?: ApiRequestOptions) =>
    get<ResolvedRateDTO>("/pricing/fx-rate", definedQuery(query), options),
  /** TAR-2: the source order in force per kind of figure, and the firm's configured banks. */
  sourcePrecedence: (query?: { context?: string }, options?: ApiRequestOptions) =>
    get<SourcePrecedenceDTO>("/pricing/source-precedence", definedQuery(query ?? {}), options),
  /** TAR-1: the tariff publisher registry with each publisher's read state. */
  tariffPublishers: (options?: ApiRequestOptions) =>
    get<{ rows: TariffPublisherDTO[] }>("/tariffs/publishers", undefined, options),
  /** TAR-1: upcoming capacity auctions, LNG slot and secondary-capacity windows. */
  capacityNotices: (query?: { days?: number; kind?: string }, options?: ApiRequestOptions) =>
    get<{ rows: CapacityNoticeDTO[] }>(
      "/capacity/notices",
      query ? Object.fromEntries(Object.entries(query).map(([key, value]) => [key, String(value)])) : undefined,
      options,
    ),
  /** Package G: the desk's calendar (holidays, auction windows, reminders), each with its source. */
  publicationCalendar: (days = 60, options?: ApiRequestOptions) =>
    get<{ items: PublicationCalendarItemDTO[]; as_of_utc: string }>("/publications/calendar", { days: String(days) }, options),
  /** Package G: every watched publication with its terms verdict and state. */
  watchedPublications: (options?: ApiRequestOptions) =>
    get<{ rows: WatchedPublicationDTO[] }>("/publications/sources", undefined, options),
  /** Package G: an administrator has checked a changed document; the dates held stay. */
  confirmWatchedPublication: (publicationId: string) =>
    post<{ row: WatchedPublicationDTO }>(`/publications/sources/${encodeURIComponent(publicationId)}/confirm`, {}),
  /** The publishers' written consents (owner, 2026-11-28) with their state. */
  publisherConsents: (options?: ApiRequestOptions) =>
    get<{ rows: PublisherConsentDTO[] }>("/publications/consents", undefined, options),
  /** An administrator withdraws a consent (audited): fetching stops at once, the data stays. */
  withdrawPublisherConsent: (publisherId: string, reason = "") =>
    post<{ row: PublisherConsentDTO }>(`/publications/consents/${encodeURIComponent(publisherId)}/withdraw`, { reason }),
  /** An administrator puts a withdrawn consent back in force (audited). */
  restorePublisherConsent: (publisherId: string) =>
    post<{ row: PublisherConsentDTO }>(`/publications/consents/${encodeURIComponent(publisherId)}/restore`, {}),
  /** NEWS-1: news and events from registered public sources, my book's first. */
  news: (filters: NewsFilterInput = {}, options?: ApiRequestOptions) =>
    get<NewsItemDTO[], ApiMeta & { sources?: NewsSourceDTO[]; order?: string; advisory?: string; category_counts?: Record<string, number> }>(
      "/news",
      newsParams(filters),
      options,
    ),
  newsItem: (itemId: string, options?: ApiRequestOptions) =>
    get<NewsItemDetailDTO>(`/news/${encodeURIComponent(itemId)}`, undefined, options),
  /** The AI note when allowed and grounded, else the rule note (it records an audit row). */
  newsNote: (itemId: string, language: "en" | "zh-CN") =>
    postRead<NewsNoteDTO>(`/news/${encodeURIComponent(itemId)}/note`, { language }),
  /** Prices → Prompt: live WD/DA for one hub and today's post-trade performance. */
  promptMarket: (hub: string, options?: ApiRequestOptions) =>
    get<PromptMarketDTO>("/market/prompt", { hub }, options),
  /** Hub → product kind → tenor: the caller's entitled daily series (the instrument picker). */
  marketInstruments: (options?: ApiRequestOptions) =>
    get<InstrumentCatalogueDTO>("/market/instruments", undefined, options),
  /** A pair's rate for a delivery period: forward by interest parity, licensed, or spot. */
  fxForward: (
    query: { base: string; quote: string; product?: string; value_date?: string; as_of?: string },
    options?: ApiRequestOptions,
  ) =>
    get<FxForwardDTO>(
      "/market/fx-forward",
      Object.fromEntries(Object.entries(query).filter((entry): entry is [string, string] => typeof entry[1] === "string")),
      options,
    ),
  /** Prices into one unit, each with its normalisation record (server-side factors and FX). */
  normaliseMarket: (body: NormaliseRequestDTO, options?: ApiRequestOptions) =>
    postRead<NormaliseResponseDTO>("/market/normalise", body, options),
  /**
   * The declared Data Product catalogue with this caller's entitlement verdict
   * (Architecture V2 Wave 4).
   *
   * A deployment without a runtime database still serves the declared contract and reports
   * freshness as `UNKNOWN` rather than a fabricated zero, so the surface renders what it
   * receives instead of assuming a measured value is always present.
   */
  /**
   * Queue one MANUAL ingestion run for a source (Architecture V2 Wave 4/8 operator path).
   *
   * The route queues the run and returns it; the dataops worker executes it. The platform's own
   * guards (credential state, circuit breaker, certification) still decide whether the run will
   * produce data, so the surface discloses what it sees instead of pre-empting the platform.
   */
  /**
   * Approve a public source (ENTSOG, GIE) for the firm: ADMIN only, checked on the server. The
   * administrator has read the provider's terms summary; the server records who, when and why,
   * audits it and runs the bounded live validation the ingestion gate requires.
   */
  approveSource: (sourceId: string, reason: string, acceptTerms: boolean, options?: ApiRequestOptions) =>
    post<SourceApprovalResultDTO>(
      `/sources/${encodeURIComponent(sourceId)}/approve`,
      { reason, accept_terms: acceptTerms },
      options,
    ),
  /**
   * Withdraw a public-source approval (ADMIN, audited). The caller confirmed it: reads stop at
   * the next scheduled run and the source reads "Not approved yet"; stored data is kept.
   */
  revokeSourceApproval: (sourceId: string, reason: string) =>
    deleteWithBody<{ source_id: string; state: string; changed: boolean }>(
      `/sources/${encodeURIComponent(sourceId)}/approve`,
      { reason, confirm: true },
    ),
  requestSourceRun: (sourceId: string, reason: string, options?: ApiRequestOptions) =>
    post<Record<string, unknown>>(
      `/sources/${encodeURIComponent(sourceId)}/run`,
      { reason },
      options,
    ),
});
