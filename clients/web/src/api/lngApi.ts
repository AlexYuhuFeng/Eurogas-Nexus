/** The LNG desk's reads and actions (`/lng/...`). */

import { fxParams } from "./weatherForecasts";
import type { CargoHypotheticalDTO, CargoHypotheticalRequestDTO } from "./cargoHypothetical";
import type {
  ApiRequestOptions,
  CargoEconomicsDTO,
  CargoHedgeLegDTO,
  CargoInput,
  CargoPlanBoardLineDTO,
  CargoPlanChangeDTO,
  CargoPlanDTO,
  DisruptionDecisionDTO,
  DisruptionFrontierDTO,
  DisruptionFxQuery,
  DisruptionOptionDetailDTO,
  DisruptionOptionsDTO,
  FreightRouteDTO,
  GovernedSaveDTO,
  LngObsDTO,
  LngTariffOperatorDTO,
  LngTerminalTariffDTO,
  LngTerminalTariffRegisterDTO,
  PipelineOutageLinksDTO,
} from "./types/index";
import type { ApiTransport } from "./client";

export const createLngApi = ({ get, post, put }: ApiTransport) => ({
  lngObservations: (options?: ApiRequestOptions) => get<LngObsDTO[]>("/lng/observations", undefined, options),
  lngTerminalTariffRegister: (options?: ApiRequestOptions) =>
    get<LngTerminalTariffRegisterDTO>("/lng/terminal-tariffs", undefined, options),
  reviewLngTerminalTariff: (tariffId: string) =>
    post<LngTerminalTariffDTO>(`/lng/terminal-tariffs/${encodeURIComponent(tariffId)}/review`, {}),
  recordLngTariffOperatorTerms: (operator: string, body: { permitted: boolean; reference: string }) =>
    put<LngTariffOperatorDTO>(`/lng/terminal-tariffs/operators/${encodeURIComponent(operator)}`, body),
  freightRoutes: (options?: ApiRequestOptions) =>
    get<FreightRouteDTO[]>("/lng/freight-routes", undefined, options),
  saveFreightRoute: (
    routeId: string,
    body: Omit<FreightRouteDTO, "route_id" | "version" | "recorded_by" | "recorded_at_utc" | "provenance"> & {
      change_reason?: string;
    },
  ) =>
    put<Partial<FreightRouteDTO> & GovernedSaveDTO>(`/lng/freight-routes/${encodeURIComponent(routeId)}`, body),
  cargoEconomics: (body: {
    arrival_month: string;
    product?: "spot" | "term" | "prompt" | "annual";
    cargoes: CargoInput[];
    terminal_ids?: string[];
    terminal_inputs?: Record<string, { entry_per_mwh?: number; gas_in_kind_pct?: number; regas_per_mwh?: number }>;
    /** EUA in EUR/t for the carbon items; default the snapshot's, else the desk standard. */
    eua_eur_t?: number;
    /** The delivered spread by arrival month for the first FOB cargo (design C.4); 0 for none. */
    series_months?: number;
    series_terminal_id?: string;
    /** Henry Hub against the hub, daily, over this many days (design C.4); 0 for none. */
    history_days?: number;
    /** Terminals in several currencies rank in this currency at the arrival month's FX. */
    reporting_currency?: "EUR" | "GBP" | "USD";
    /** The assumption set to read; default the organisation's approved one. */
    assumption_set_id?: string;
  }, options?: ApiRequestOptions) => post<CargoEconomicsDTO>("/lng/cargo-economics", body, options),
  /** A cargo the desk might have, priced at the terminals that could take it (a read). */
  cargoHypothetical: (body: CargoHypotheticalRequestDTO, options?: ApiRequestOptions) =>
    post<CargoHypotheticalDTO>("/lng/cargo-hypothetical", body, options),
  /** The firm's cargoes in transit, one line each (slot status, last change, next step). */
  cargoPlans: (options?: ApiRequestOptions) =>
    get<CargoPlanBoardLineDTO[]>("/lng/cargoes/plans", undefined, options),
  /** One cargo from its ETA to the hub months its gas lands in, with hedge cover. */
  cargoPlan: (cargoId: string, query?: { berth_delay_hours?: number; laytime_hours?: number; demurrage_per_day?: number }, options?: ApiRequestOptions) =>
    get<CargoPlanDTO>(
      `/lng/cargoes/${encodeURIComponent(cargoId)}/plan`,
      query ? Object.fromEntries(Object.entries(query).map(([key, value]) => [key, String(value)])) : undefined,
      options,
    ),
  /** The plan against the plan under another ETA, slot or berth delay; nothing is stored. */
  cargoPlanWhatIf: (cargoId: string, body: { eta_utc?: string; slot_id?: string; berth_delay_hours?: number; laytime_hours?: number; demurrage_per_day?: number }, options?: ApiRequestOptions) =>
    post<{ change: CargoPlanChangeDTO }>(`/lng/cargoes/${encodeURIComponent(cargoId)}/plan/what-if`, body, options),
  /** LNG-3: the book's re-optimisation as it bears on one cargo (options, frontier, default).
   * LNG-4: every option with its flags and consequences, the recommended set, and the
   * cargo's demurrage at the FX choice (`fx`, ECB by default). */
  disruptionOptions: (cargoId: string, options?: ApiRequestOptions, fx?: DisruptionFxQuery) =>
    get<DisruptionOptionsDTO>(`/lng/cargoes/${encodeURIComponent(cargoId)}/disruption-options`, fxParams(fx), options),
  /** One option in full: legs, arithmetic per scenario with each line's sources, the mandates it moves. */
  disruptionOption: (cargoId: string, optionId: string, options?: ApiRequestOptions, fx?: DisruptionFxQuery) =>
    get<DisruptionOptionDetailDTO>(
      `/lng/cargoes/${encodeURIComponent(cargoId)}/disruption-options/${encodeURIComponent(optionId)}`,
      fxParams(fx),
      options,
    ),
  /** Record the option a person chose (audited). A record only: nothing is booked or sent.
   * LNG-4: an option that breaks a contract may be chosen; the record keeps its consequences
   * and the FX choice the figures were read at. */
  chooseDisruptionOption: (cargoId: string, optionId: string, note?: string, fx?: DisruptionFxQuery) =>
    post<DisruptionDecisionDTO>(
      `/lng/cargoes/${encodeURIComponent(cargoId)}/disruption-options/${encodeURIComponent(optionId)}/choose`,
      { note: note ?? null, ...(fx ?? {}) },
    ),
  /** The whole book's options and frontier, optionally with a pipeline supply curtailed. */
  disruptionFrontier: (
    query: { book_id: string; curtail_supply?: string; curtail_from?: string; curtail_to?: string; curtail_mwh_per_day?: number } & DisruptionFxQuery,
    options?: ApiRequestOptions,
  ) =>
    get<DisruptionFrontierDTO>(
      "/lng/disruption/frontier",
      Object.fromEntries(Object.entries(query).filter(([, value]) => value !== undefined).map(([key, value]) => [key, String(value)])),
      options,
    ),
  /** LNG-4: the REMIT messages linked to a pipeline supply, why, and the days each curtails. */
  pipelineOutageLinks: (supplyId: string, options?: ApiRequestOptions) =>
    get<PipelineOutageLinksDTO>(`/lng/pipeline-supplies/${encodeURIComponent(supplyId)}/outage-links`, undefined, options),
  /** LNG-4: whether linked outages curtail the supply (auto) or only the days entered by hand (manual); audited. */
  setPipelineOutageOverride: (
    supplyId: string,
    body: { outage_mode: "auto" | "manual"; curtailed?: [string, number][]; reason?: string },
  ) => put<PipelineOutageLinksDTO>(`/lng/pipeline-supplies/${encodeURIComponent(supplyId)}/outage-override`, body),
  /** Replace the hedge legs that cover a cargo (a short hedge is negative MWh). */
  saveCargoHedges: (cargoId: string, legs: CargoHedgeLegDTO[]) =>
    put<{ cargo_id: string; legs: number; events?: unknown }>(`/lng/cargoes/${encodeURIComponent(cargoId)}/hedges`, { legs }),
});
