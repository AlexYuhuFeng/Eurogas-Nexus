/** Portfolio, contracts, review, decision cases, analysis, opportunities, route cost, optimization and research. */

import type {
  EvaluationDTO,
  InterpretationDTO,
  SpreadBoardDTO,
  StrategySpecDTO,
} from "./spreads";
import type {
  AnalysisRequestDTO,
  AnalysisResultDTO,
  AnalysisSnapshotDTO,
  ApiRequestOptions,
  AskAnswerDTO,
  AssumptionSetSummaryDTO,
  CapacityContractDTO,
  ChangeRequestDTO,
  ContractPriceDTO,
  CreditExposureRowDTO,
  DailyBalanceDTO,
  DecisionCaseCreateInputDTO,
  DecisionCaseDTO,
  DecisionCaseEvidenceInputDTO,
  DecisionCaseSummaryDTO,
  DeliveryPerformanceDTO,
  DeskBriefDTO,
  ExplainSubject,
  ExplanationDTO,
  FourEyesWriteDTO,
  GlossaryContextDTO,
  GlossaryTermDTO,
  GovernedSaveDTO,
  HedgeApprovalInput,
  HedgeApprovalRowDTO,
  JobDTO,
  LngTerminalTermsDTO,
  LngTerminalTermsInput,
  MandateUsageRowDTO,
  MapSituationDTO,
  NominationScheduleResultDTO,
  NominationWindowReadDTO,
  NominationWindowRequestDTO,
  OntologyDTO,
  OpportunityDetailDTO,
  OpportunityListDTO,
  OptimizationRunDTO,
  PortfolioOptimizationRequestDTO,
  PortfolioOptimizationResultDTO,
  PortfolioPnlSnapshotDTO,
  PositionLadderDTO,
  ResourcePoolOptionsDTO,
  ReviewDecisionDTO,
  ReviewDecisionInputDTO,
  RouteCandidateDTO,
  RouteEligibilityDTO,
  RouteRecommendationRequestDTO,
  RouteRecommendationResultDTO,
  ScreenOrderObservationDTO,
  SellDownInput,
  SellDownPlanDTO,
  SpreadAnalysisDTO,
  SpreadLegInputDTO,
  SpreadRuleInputDTO,
  SpreadSeriesDTO,
  StorageDispatchRequestDTO,
  StorageDispatchResultDTO,
  TariffEntriesViewDTO,
  TariffEntryDTO,
  TariffEntryRequestDTO,
  TariffPublicationDTO,
  TradingBookInput,
  TradingBooksDTO,
  TsoTariffsResultDTO,
  TypedContractInputDTO,
  UpstreamContractDTO,
  UpstreamContractInputDTO,
  UpstreamContractRevisionDTO,
  UpstreamContractRevisionListDTO,
} from "./types/index";
import type { ApiTransport } from "./client";

export const createPortfolioApi = ({ get, post, put }: ApiTransport) => ({
  reviewDecisions: (params?: { entity_type?: string; entity_id?: string; limit?: string }, options?: ApiRequestOptions) =>
    get<ReviewDecisionDTO[]>("/review/decisions", params, options),
  /**
   * Architecture V2 Decision Cases: the container that turns analysis into
   * reviewable, human-owned decision evidence. A Decision Record is evidence and
   * rationale, never approval to execute anything.
   */
  decisionCases: (params?: { status?: string; limit?: string }, options?: ApiRequestOptions) =>
    get<DecisionCaseSummaryDTO[]>("/decision-cases", params, options),
  decisionCase: (caseId: string, options?: ApiRequestOptions) =>
    get<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}`, undefined, options),
  createDecisionCase: (body: DecisionCaseCreateInputDTO) =>
    post<DecisionCaseDTO>("/decision-cases", body),
  attachDecisionCaseEvidence: (caseId: string, body: DecisionCaseEvidenceInputDTO) =>
    post<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}/evidence`, body),
  reopenDecisionCase: (caseId: string) =>
    post<DecisionCaseDTO>(`/decision-cases/${encodeURIComponent(caseId)}/reopen`, {}),
  /**
   * Start a dataset build as a background job (`POST /api/research/datasets`, `background`).
   * The answer is the QUEUED job at once; follow it with `job`/`jobs`. Its `dataset_snapshot:`
   * output names the stored snapshot. The dataset builder is a deferred capability: a server
   * that does not serve it answers 404.
   */
  startDatasetBuild: (datasetSpec: Record<string, unknown>, snapshotId?: string | null) =>
    post<JobDTO>("/research/datasets", {
      dataset_spec: datasetSpec,
      snapshot_id: snapshotId ?? null,
      materialize: true,
      background: true,
    }),
  recordReviewDecision: (body: ReviewDecisionInputDTO) =>
    post<ReviewDecisionDTO>("/review/decisions", body),
  screenOrders: (options?: ApiRequestOptions) => get<ScreenOrderObservationDTO[]>("/portfolio/screen-orders", undefined, options),
  pnlSnapshots: (options?: ApiRequestOptions) => get<PortfolioPnlSnapshotDTO[]>("/portfolio/pnl-snapshots", undefined, options),
  /** The business ontology, with the units authority's conversion factors. */
  ontology: (options?: ApiRequestOptions) => get<OntologyDTO>("/analysis/ontology", undefined, options),
  /** A question from the answer bar, answered from the caller's Today facts. */
  ask: (question: string, language: "en" | "zh-CN", options?: ApiRequestOptions) =>
    post<AskAnswerDTO>("/analysis/ask", { question, language }, options),
  explain: (subject: ExplainSubject, id: string, language: "en" | "zh-CN") =>
    post<ExplanationDTO>("/analysis/explain", { subject, id, language }),
  deskBrief: (kind: "morning" | "eod", language: "en" | "zh-CN") =>
    post<DeskBriefDTO>("/analysis/brief", { kind, language }),
  opportunities: (options?: ApiRequestOptions) => get<OpportunityListDTO>("/opportunities", undefined, options),
  opportunity: (opportunityId: string, options?: ApiRequestOptions) =>
    get<OpportunityDetailDTO>(`/opportunities/${encodeURIComponent(opportunityId)}`, undefined, options),
  evaluateOpportunities: () => post<Record<string, unknown>>("/opportunities/evaluations", {}),
  setOpportunityState: (
    opportunityId: string,
    body: { action: "dismiss" | "restore" | "watch" | "unwatch"; reason?: string; note?: string },
  ) => put<Record<string, unknown>>(`/opportunities/${encodeURIComponent(opportunityId)}/state`, body),
  openOpportunityCase: (opportunityId: string) =>
    post<{ case: { case_id: string } | null; evidence_ref: string }>(
      `/opportunities/${encodeURIComponent(opportunityId)}/case`,
      {},
    ),
  routeEligibility: (options?: ApiRequestOptions) => get<RouteEligibilityDTO[]>("/contracts/routes", undefined, options),
  routeCandidates: (options?: ApiRequestOptions) => get<{ route_candidates: RouteCandidateDTO[] }>("/route-cost/route-candidates", undefined, options),
  tsoTariffs: (options?: ApiRequestOptions) => get<TsoTariffsResultDTO>("/route-cost/tso-tariffs", undefined, options),
  upstreamContracts: (options?: ApiRequestOptions) => get<UpstreamContractDTO[]>("/route-cost/upstream-contracts", undefined, options),
  retiredUpstreamContracts: (options?: ApiRequestOptions) =>
    get<UpstreamContractDTO[]>("/route-cost/upstream-contracts", { include_retired: "true" }, options),
  /** Retire or reinstate a contract against the version the user looked at (audited). */
  setContractLifecycle: (contractId: string, action: "retire" | "reinstate", reason: string, editToken: string) =>
    post<UpstreamContractDTO>(
      `/route-cost/upstream-contracts/${encodeURIComponent(contractId)}/${action}`,
      { reason, expected_edit_token: editToken },
    ),
  contractPrice: (contractId: string, month: string, options?: ApiRequestOptions) =>
    get<ContractPriceDTO>(`/contracts/${encodeURIComponent(contractId)}/price`, { month }, options),
  saveUpstreamContract: (body: UpstreamContractInputDTO | TypedContractInputDTO) =>
    post<UpstreamContractDTO>("/route-cost/upstream-contracts", body),
  /**
   * One bounded page of a contract's captured economic revisions, oldest
   * first. The revisions are capture-time evidence: not a complete history
   * and not payment terms. No capture is created by reading, and no revision
   * is ever re-attributed; transport only, no client arithmetic.
   */
  upstreamContractRevisions: (
    contractId: string,
    params?: { limit?: number; offset?: number },
    options?: ApiRequestOptions,
  ) =>
    get<UpstreamContractRevisionListDTO>(
      `/route-cost/upstream-contracts/${encodeURIComponent(contractId)}/revisions`,
      {
        ...(params?.limit ? { limit: String(params.limit) } : {}),
        ...(params?.offset ? { offset: String(params.offset) } : {}),
      },
      options,
    ),
  /** One captured revision, scoped to its contract; a cross-contract id is a 404. */
  upstreamContractRevision: (
    contractId: string,
    contractRevisionId: string,
    options?: ApiRequestOptions,
  ) =>
    get<UpstreamContractRevisionDTO>(
      `/route-cost/upstream-contracts/${encodeURIComponent(contractId)}/revisions/${encodeURIComponent(contractRevisionId)}`,
      undefined,
      options,
    ),
  resourcePoolOptions: (options?: ApiRequestOptions) => get<ResourcePoolOptionsDTO>("/route-cost/resource-pool/options", undefined, options),
  recommendRouteAllocation: (body: RouteRecommendationRequestDTO, options?: ApiRequestOptions) =>
    post<RouteRecommendationResultDTO>("/route-cost/recommend", body, options),
  optimizeResourcePool: (body: PortfolioOptimizationRequestDTO, options?: ApiRequestOptions) =>
    post<PortfolioOptimizationResultDTO>("/route-cost/resource-pool/optimize", body, options),
  capacityContracts: () => get<CapacityContractDTO[]>("/contracts/capacity"),
  decisionHandoff: (caseId: string) =>
    get<Record<string, unknown>>(`/decision-cases/${encodeURIComponent(caseId)}/handoff`),
  mapSituation: (outageHorizonDays = 14, options?: ApiRequestOptions, historyDays = 0) =>
    get<MapSituationDTO>(
      "/portfolio/map-situation",
      historyDays > 0
        ? { outage_horizon_days: String(outageHorizonDays), history_days: String(historyDays) }
        : { outage_horizon_days: String(outageHorizonDays) },
      options,
    ),
  positionLadder: (
    months = 12,
    options?: ApiRequestOptions,
    view: { groupBy?: string; reportingCurrency?: string; shocks?: string[] } = {},
  ) => {
    const params = new URLSearchParams({ months: String(months) });
    if (view.groupBy && view.groupBy !== "hub") params.set("group_by", view.groupBy);
    if (view.reportingCurrency) params.set("reporting_currency", view.reportingCurrency);
    // Tenor shocks (#53), repeated: HUB:YYYY-MM:delta per MWh.
    for (const shock of view.shocks ?? []) params.append("shock", shock);
    return get<PositionLadderDTO>("/portfolio/position-ladder", params, options);
  },
  creditExposure: (options?: ApiRequestOptions) =>
    get<{ rows: CreditExposureRowDTO[]; as_of: string; estimate_label?: string | null; last_import_at_utc?: string | null }>("/portfolio/credit-exposure", undefined, options),
  mandateUsage: (options?: ApiRequestOptions) =>
    get<{ rows: MandateUsageRowDTO[]; as_of: string; estimate_label?: string | null; last_import_at_utc?: string | null }>("/portfolio/mandate-usage", undefined, options),
  deliveryPerformance: (days = 90, contractId?: string, options?: ApiRequestOptions) =>
    get<DeliveryPerformanceDTO>(
      "/contracts/delivery-performance",
      { days: String(days), ...(contractId ? { contract_id: contractId } : {}) },
      options,
    ),
  lngTerminalTerms: (options?: ApiRequestOptions) =>
    get<{ rows: LngTerminalTermsDTO[] }>("/portfolio/lng-terminal-terms", undefined, options),
  saveLngTerminalTerms: (terminalId: string, body: LngTerminalTermsInput) =>
    put<GovernedSaveDTO>(`/portfolio/lng-terminal-terms/${encodeURIComponent(terminalId)}`, body),
  tariffEntries: (options?: ApiRequestOptions) =>
    get<TariffEntriesViewDTO>("/route-cost/tariff-entries", undefined, options),
  recordTariffEntry: (body: TariffEntryRequestDTO) => post<TariffEntryDTO>("/route-cost/tariff-entries", body),
  reviewTariffEntry: (entryId: string) =>
    post<TariffEntryDTO>(`/route-cost/tariff-entries/${encodeURIComponent(entryId)}/review`, {}),
  withdrawTariffEntry: (entryId: string, reason: string) =>
    post<TariffEntryDTO>(`/route-cost/tariff-entries/${encodeURIComponent(entryId)}/withdraw`, { reason }),
  /** The firm's assumption sets the caller may read (organisation and visible books). */
  assumptionSets: (options?: ApiRequestOptions) =>
    get<{ sets: AssumptionSetSummaryDTO[] }>("/assumption-sets", undefined, options),
  tariffPublications: (options?: ApiRequestOptions) =>
    get<{ rows: TariffPublicationDTO[] }>("/route-cost/tariff-publications", undefined, options),
  saveTariffPublication: (
    publicationId: string,
    body: { tso: string; country: string | null; gas_year: string; status: string; url: string | null; mark_reviewed: boolean },
  ) => put<TariffPublicationDTO>(`/route-cost/tariff-publications/${encodeURIComponent(publicationId)}`, body),
  dailyBalance: (
    query: { hub: string; days?: number; short_premium_per_mwh?: number; long_discount_per_mwh?: number },
    options?: ApiRequestOptions,
  ) =>
    get<DailyBalanceDTO>(
      "/portfolio/daily-balance",
      Object.fromEntries(
        Object.entries(query)
          .filter(([, value]) => value !== undefined && value !== null && !Number.isNaN(value))
          .map(([key, value]) => [key, String(value)]),
      ),
      options,
    ),
  hedgeApprovals: (options?: ApiRequestOptions) =>
    get<{
      rows: HedgeApprovalRowDTO[];
      /** Contracts a band can be approved for: identity and hub, no commercial terms. */
      contracts: { contract_id: string; contract_name: string; hub: string }[];
    }>("/portfolio/hedge-approvals", undefined, options),
  /** P-17: proposals the caller made or may decide, and which writes need a second person. */
  changeRequests: (state: "pending" | "decided" | "all" = "pending", options?: ApiRequestOptions) =>
    get<{ changes: ChangeRequestDTO[]; four_eyes: FourEyesWriteDTO[] }>(
      "/portfolio/change-requests",
      { state },
      options,
    ),
  approveChangeRequest: (changeId: string) =>
    post<ChangeRequestDTO>(`/portfolio/change-requests/${encodeURIComponent(changeId)}/approve`, {}),
  rejectChangeRequest: (changeId: string, note: string) =>
    post<ChangeRequestDTO>(`/portfolio/change-requests/${encodeURIComponent(changeId)}/reject`, { note }),
  withdrawChangeRequest: (changeId: string, note = "") =>
    post<ChangeRequestDTO>(`/portfolio/change-requests/${encodeURIComponent(changeId)}/withdraw`, { note }),
  saveHedgeApproval: (contractId: string, body: HedgeApprovalInput) =>
    put<GovernedSaveDTO>(`/portfolio/hedge-approvals/${encodeURIComponent(contractId)}`, body),
  sellDownPlan: (body: SellDownInput, options?: ApiRequestOptions) =>
    post<SellDownPlanDTO>("/portfolio/sell-down-plan", body, options),
  tradingBooks: (options?: ApiRequestOptions) => get<TradingBooksDTO>("/portfolio/books", undefined, options),
  saveTradingBook: (bookId: string, body: TradingBookInput) =>
    put<{ book_id: string; created: boolean; contracts_assigned: number; orders_assigned: number }>(
      `/portfolio/books/${encodeURIComponent(bookId)}`,
      body,
    ),
  spreadSeries: (options?: ApiRequestOptions) => get<SpreadSeriesDTO[]>("/research/spread-series", undefined, options),
  spreadAnalysis: (
    body: { legs: SpreadLegInputDTO[]; date_from?: string | null; date_to?: string | null; rule: SpreadRuleInputDTO },
    options?: ApiRequestOptions,
  ) => post<SpreadAnalysisDTO>("/research/spread-analysis", body, options),
  /** Research → Spreads: a description into a StrategySpec, with its questions. */
  spreadsInterpret: (body: { text: string; language: "en" | "zh-CN" }, options?: ApiRequestOptions) =>
    post<InterpretationDTO>("/research/spreads/interpret", body, options),
  /** Research → Spreads: a spec's checks and its result, every figure from the engine. */
  /** Research → Spreads: the desk's spread board (focus hubs first, then the majors). */
  spreadsBoard: (hubs: readonly string[] = [], options?: ApiRequestOptions, pairs?: string) =>
    get<SpreadBoardDTO>(
      "/research/spreads/board",
      hubs.length || pairs ? { ...(hubs.length ? { hubs: hubs.join(",") } : {}), ...(pairs ? { pairs } : {}) } : undefined,
      options,
    ),
  spreadsEvaluate: (spec: StrategySpecDTO, options?: ApiRequestOptions) =>
    post<EvaluationDTO>("/research/spreads/evaluate", { spec }, options),
  /**
   * Record an Analysis Snapshot from the Active Context (Architecture V2 Wave 4).
   *
   * The route is GOVERNED and refuses the write without a runtime database, because a snapshot
   * is persisted evidence rather than a derived read. Context keys outside the declared subset
   * are refused with `active_context_key_unsupported` instead of being dropped, so the caller
   * learns which dimension the platform cannot express.
   */
  createAnalysisSnapshot: (
    body: { as_of_utc: string; active_context: Record<string, string> },
    options?: ApiRequestOptions,
  ) => post<AnalysisSnapshotDTO>("/analysis-snapshots", body, options),
  /**
   * Recent Analysis Snapshots, newest first (Architecture V2 Wave 4).
   *
   * A snapshot descriptor is lineage metadata: it names the version set a run can cite as its
   * reproducibility reference. A deployment without a runtime database returns an empty list
   * with a warning rather than an error, so the surface can say "none recorded" honestly
   * instead of showing a failure.
   */
  analysisSnapshots: (params?: { limit?: number }, options?: ApiRequestOptions) =>
    get<AnalysisSnapshotDTO[]>(
      "/analysis-snapshots",
      params ? { limit: String(params.limit) } : undefined,
      options,
    ),
  glossary: (lang: string = "en", params?: { category?: string; q?: string }, options?: ApiRequestOptions) =>
    get<GlossaryTermDTO[]>("/glossary", { lang, ...(params ?? {}) }, options),
  glossaryContext: (
    term: string,
    params?: { lang?: string; duration_start_utc?: string; duration_end_utc?: string },
  ) =>
    get<GlossaryContextDTO>(`/glossary/${encodeURIComponent(term)}/context`, params),
  analysisQuery: (body: AnalysisRequestDTO) => post<AnalysisResultDTO>("/analysis/query", body),
  /**
   * The two desk assessments, and the run record that makes them checkable (register C14/D8).
   *
   * Assessment only: `nomination-window` evaluates instructions against window rules and returns
   * accepted or adjusted quantities, and `storage-dispatch` returns a per-period inject/withdraw
   * plan. Neither submits a nomination, a booking or a trade - the platform has no execution
   * semantics by design.
   */
  optimizeNominationWindow: (body: NominationWindowRequestDTO) =>
    post<NominationScheduleResultDTO>("/optimization/nomination-window", body),
  optimizeStorageDispatch: (body: StorageDispatchRequestDTO) =>
    post<StorageDispatchResultDTO>("/optimization/storage-dispatch", body),
  optimizationRun: (runId: string, options?: ApiRequestOptions) =>
    get<OptimizationRunDTO>(`/optimization/runs/${encodeURIComponent(runId)}`, undefined, options),
  /**
   * The declared nomination windows for one gas day - the desk's clock.
   *
   * A read of the deployment's own declaration, not an optimization: the query parameter is
   * optional, and omitting it asks for the gas day containing the current UTC instant. The route
   * reports an unconfigured runtime database as an unread input rather than as an empty schedule,
   * so the caller keeps the whole envelope and reads the posture from `meta`.
   */
  nominationWindows: (gasDay?: string, options?: ApiRequestOptions) =>
    get<NominationWindowReadDTO>(
      "/optimization/nomination-windows",
      gasDay ? { gas_day: gasDay } : undefined,
      options,
    ),
  /** What Book -> Planning starts from: contracts in execution, the TSO calendar, storage. */
  planningInputs: (gasDay?: string, options?: ApiRequestOptions) =>
    get<import("@/app/model/planningPrefill").PlanningInputsDTO>(
      "/optimization/planning-inputs",
      gasDay ? { gas_day: gasDay } : undefined,
      options,
    ),
});
