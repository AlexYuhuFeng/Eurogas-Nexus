import { useEffect, useMemo, useState } from "react";
import { getLngMilpTerminalInputs, optimizeLngFleetMilp } from "@/api/client";
import type {
  LngMilpHeldInputDTO,
  LngMilpHeldTerminalDTO,
  LngMilpOptimizeResultDTO,
  LngMilpTerminalInputName,
  LngMilpTerminalInputsDTO,
} from "@/api/quantApi";
import { extractHubPrices } from "@/app/model/curvePaste";
import {
  buildLngMilpRequest,
  defaultVoyages,
  LNG_MILP_HORIZON_DAYS,
  LNG_MILP_TERMINAL_INPUTS,
  resolveTerminalInput,
  resolveTerminals,
  voyageKey,
  type LngMilpTypedInputName,
  type LngMilpVoyagePanelInput,
} from "@/app/model/lngMilpRequest";
import { displayNumber } from "@/app/time/displayTime";
import { plainDecimal } from "@/app/time/valueFormat";
import { Button, DataGrid, EvidenceBlock, Fold, RecordPicker, type RecordOption } from "@/components/ui";
import { LngMilpArrivalDays } from "@/components/LngMilpArrivalDays";
import { ManualInputsNote } from "@/components/ui/ManualInputsNote";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface LngMilpBoardCargoSummary {
  readonly cargo_id: string;
  readonly delivered_mwh: number | null;
}

interface LngMilpFrontierSectionProps {
  readonly t: Translate;
  readonly cargoes?: readonly LngMilpBoardCargoSummary[];
}

type TypedValues = Record<string, Partial<Record<LngMilpTypedInputName, string>>>;
type VoyageEdits = Record<string, { days?: string; cost?: string }>;

function num(raw: string): number | null {
  const value = Number(raw.trim());
  return Number.isFinite(value) ? value : null;
}

function eur(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const sign = value > 0 ? "+" : "";
  return `${sign}${displayNumber(Math.round(value), { maximumFractionDigits: 0 })} EUR`;
}

/** The held value as the text an input starts with. */
function heldText(held: LngMilpHeldInputDTO): string {
  return held.basis !== "missing" && held.value !== null ? String(held.value) : "";
}

/**
 * One input of a chosen terminal: the held value (or an empty box with the reason it is not
 * held), a mark when it is indicative or typed by hand, and its source folded on demand.
 */
function TerminalInput({
  t,
  terminalId,
  name,
  held,
  typed,
  onType,
}: {
  readonly t: Translate;
  readonly terminalId: string;
  readonly name: LngMilpTypedInputName;
  readonly held: LngMilpHeldInputDTO;
  readonly typed: string | undefined;
  readonly onType: (text: string | undefined) => void;
}) {
  const resolved = resolveTerminalInput(held, typed);
  const id = `milp-${terminalId}-${name}`;
  const shown = typed ?? heldText(held);
  const mark = resolved.handEntered
    ? t("quant.lng_milp.by_hand")
    : held.basis === "indicative"
      ? t("quant.lng_milp.basis_indicative")
      : null;
  return (
    <span className="decision-assessment-field" data-milp-input={name} data-basis={held.basis}>
      <label className="field-label" htmlFor={id}>
        {t(`quant.lng_milp.input_${name}`)} ({held.unit})
      </label>
      <input
        id={id}
        type="text"
        inputMode="decimal"
        value={shown}
        placeholder={held.basis === "missing" ? t("quant.lng_milp.enter_value") : undefined}
        onChange={(e) => onType(e.target.value === heldText(held) ? undefined : e.target.value)}
      />
      {mark && <span className="muted" data-milp-mark={mark}>{mark}</span>}
      <Fold quiet summary={t("quant.lng_milp.source")}>
        {held.basis === "missing" ? (
          <p className="muted">{held.reason}</p>
        ) : (
          <ul>
            <li>{held.source}</li>
            {held.as_of && <li>{t("quant.lng_milp.as_of", { when: held.as_of })}</li>}
            <li>{t(`quant.lng_milp.basis_${held.basis}`)}</li>
          </ul>
        )}
      </Fold>
    </span>
  );
}

/**
 * Collapsible LNG Multi-Cargo Fleet MILP & Switching Price Frontier drawer inside `CargoBoard`.
 * The trader picks receiving terminals from those the product holds
 * (`GET /api/lng/milp/terminal-inputs`); each value is pre-filled with its source, may be
 * overridden, and is typed where the product holds none. `POST /api/lng/milp/optimize` states
 * which inputs were typed. Advisory only (`AGENTS.md` Rule 8).
 */
/** The backend states demurrage per assignment; the board shows their sum. */
function totalDemurrage(result: LngMilpOptimizeResultDTO): number {
  return result.assignments.reduce((sum, row) => sum + row.demurrage_cost_eur, 0);
}

export function LngMilpFrontierSection({ t, cargoes = [] }: LngMilpFrontierSectionProps) {
  const [selectedBoardCargoId, setSelectedBoardCargoId] = useState("");
  const [cargoId, setCargoId] = useState("CARGO-1");
  const [loadedMwh, setLoadedMwh] = useState("1000000");
  const [loadedFromBoard, setLoadedFromBoard] = useState(false);
  const [pasteText, setPasteText] = useState("");
  const [opened, setOpened] = useState(false);
  const [held, setHeld] = useState<LngMilpTerminalInputsDTO | null>(null);
  const [heldError, setHeldError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [typed, setTyped] = useState<TypedValues>({});
  const [typedDays, setTypedDays] = useState<Record<string, string>>({});
  const [voyageEdits, setVoyageEdits] = useState<VoyageEdits>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<LngMilpOptimizeResultDTO | null>(null);
  const [resultMeta, setResultMeta] = useState<unknown>(null);

  const cargoMwh = num(loadedMwh);
  // The regas charge is stated per MWh of this cargo: read again when the cargo size changes.
  useEffect(() => {
    if (!opened) return undefined;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      getLngMilpTerminalInputs(
        cargoMwh !== null && cargoMwh > 0
          ? { cargoMwh, horizonDays: LNG_MILP_HORIZON_DAYS }
          : { horizonDays: LNG_MILP_HORIZON_DAYS },
        { signal: controller.signal },
      )
        .then((response) => {
          setHeld(response.data);
          setHeldError(null);
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted) return;
          setHeldError(err instanceof Error ? err.message : t("quant.common.request_failed"));
        });
    }, 400);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [opened, cargoMwh, t]);

  const terminalOptions = useMemo<RecordOption[] | null>(
    () =>
      held === null
        ? null
        : held.terminals.map((terminal) => ({
            id: terminal.terminal_id,
            label: terminal.name,
            detail: [terminal.hub, terminal.country].filter(Boolean).join(" · "),
            keywords: [terminal.hub, terminal.terminal_id, terminal.country ?? ""],
          })),
    [held],
  );
  const heldTerminals: readonly LngMilpHeldTerminalDTO[] = held?.terminals ?? [];
  const chosenTerminals = chosen
    .map((id) => heldTerminals.find((terminal) => terminal.terminal_id === id))
    .filter((terminal): terminal is LngMilpHeldTerminalDTO => terminal !== undefined);

  const effectiveBoardCargoId =
    selectedBoardCargoId && cargoes.some((item) => item.cargo_id === selectedBoardCargoId)
      ? selectedBoardCargoId
      : (cargoes[0]?.cargo_id ?? "");

  function applyBoardCargo(targetCargoId: string): void {
    const chosenCargo = cargoes.find((item) => item.cargo_id === targetCargoId);
    if (!chosenCargo) return;
    setCargoId(chosenCargo.cargo_id);
    if (chosenCargo.delivered_mwh !== null && Number.isFinite(chosenCargo.delivered_mwh) && chosenCargo.delivered_mwh > 0) {
      setLoadedMwh(plainDecimal(Math.round(chosenCargo.delivered_mwh), 0));
      setLoadedFromBoard(true);
    }
    setError(null);
  }

  function typeInput(terminalId: string, name: LngMilpTypedInputName, text: string | undefined): void {
    setTyped((current) => {
      const next = { ...(current[terminalId] ?? {}) };
      if (text === undefined) delete next[name];
      else next[name] = text;
      return { ...current, [terminalId]: next };
    });
  }

  function typeArrivalDays(terminalId: string, text: string | undefined): void {
    setTypedDays((current) => {
      const next = { ...current };
      if (text === undefined) delete next[terminalId];
      else next[terminalId] = text;
      return next;
    });
  }

  function applyPastedHubPrices(): void {
    const parsed = extractHubPrices(pasteText);
    const targets = chosenTerminals.filter((terminal) => parsed.pricesByHub[terminal.hub] !== undefined);
    if (targets.length === 0) {
      setError(parsed.errors[0] ?? t("quant.lng_milp.paste_missing_hubs"));
      return;
    }
    for (const terminal of targets) {
      typeInput(terminal.terminal_id, "hub_price_eur_mwh", parsed.pricesByHub[terminal.hub]);
    }
    setPasteText("");
    setError(null);
  }

  const voyages: LngMilpVoyagePanelInput[] = chosenTerminals.flatMap((terminal) =>
    defaultVoyages(terminal.terminal_id).map((voyage) => {
      const edit = voyageEdits[voyageKey(cargoId.trim(), voyage)] ?? {};
      return {
        ...voyage,
        voyageDays: num(edit.days ?? "") ?? voyage.voyageDays,
        voyageCostEur: num(edit.cost ?? "") ?? voyage.voyageCostEur,
      };
    }),
  );

  async function runMilp(): Promise<void> {
    const vol = num(loadedMwh);
    if (!cargoId.trim() || vol === null || vol <= 0) {
      setError(t("quant.lng_milp.enter_volume"));
      return;
    }
    if (chosenTerminals.length === 0) {
      setError(t("quant.lng_milp.choose_terminals"));
      return;
    }
    const resolved = resolveTerminals(heldTerminals, chosen, typed, typedDays);
    if (resolved.unfilled.length > 0) {
      setError(t("quant.lng_milp.fill_inputs", { inputs: resolved.unfilled.join("; ") }));
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const response = await optimizeLngFleetMilp(
        buildLngMilpRequest({
          cargoId,
          loadedEnergyMwh: vol,
          loadedEnergyHandEntered: !loadedFromBoard,
          terminals: resolved.terminals,
          voyages,
        }),
      );
      setResult(response.data);
      setResultMeta(response.meta);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("quant.common.request_failed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details
      className="limit-warnings"
      data-quant-panel="lng-milp-frontier"
      onToggle={(event) => {
        if ((event.currentTarget as HTMLDetailsElement).open) setOpened(true);
      }}
    >
      <summary>{t("quant.lng_milp.title")}</summary>
      <p className="muted">{t("quant.lng_milp.note")}</p>
      {cargoes.length > 0 && (
        <div className="decision-assessment-grid">
          <span className="decision-assessment-field">
            <label className="field-label" htmlFor="milp-board-cargo">{t("quant.lng_milp.board_cargo")}</label>
            <select
              id="milp-board-cargo"
              value={effectiveBoardCargoId}
              onChange={(e) => setSelectedBoardCargoId(e.target.value)}
            >
              {cargoes.map((item) => (
                <option key={item.cargo_id} value={item.cargo_id}>
                  {item.cargo_id}
                  {item.delivered_mwh !== null ? ` (${displayNumber(Math.round(item.delivered_mwh), { maximumFractionDigits: 0 })} MWh)` : ""}
                </option>
              ))}
            </select>
          </span>
        </div>
      )}
      <div className="decision-assessment-grid">
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="milp-cargo-id">{t("quant.lng_milp.cargo_id")}</label>
          <input id="milp-cargo-id" type="text" value={cargoId} onChange={(e) => setCargoId(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="milp-loaded-mwh">{t("quant.lng_milp.loaded_mwh")}</label>
          <input
            id="milp-loaded-mwh"
            type="text"
            inputMode="decimal"
            value={loadedMwh}
            onChange={(e) => {
              setLoadedMwh(e.target.value);
              setLoadedFromBoard(false);
            }}
          />
        </span>
        <RecordPicker
          id="milp-terminals"
          multiple
          label={t("quant.lng_milp.terminals")}
          options={terminalOptions}
          value={chosen}
          recentKey="lng-milp-terminal"
          emptyText={t("quant.lng_milp.no_terminals")}
          onChange={setChosen}
        />
      </div>
      {heldError && <p className="strategy-error" role="alert">{heldError}</p>}
      {held && held.terminals.length === 0 && <p className="muted">{t("quant.lng_milp.no_terminals")}</p>}
      {chosenTerminals.map((terminal) => (
        <fieldset key={terminal.terminal_id} className="decision-assessment-group" data-milp-terminal={terminal.terminal_id}>
          <legend>{terminal.name} → {terminal.hub}</legend>
          <div className="decision-assessment-grid">
            {LNG_MILP_TERMINAL_INPUTS.map((name) => (
              <TerminalInput
                key={name}
                t={t}
                terminalId={terminal.terminal_id}
                name={name}
                held={terminal.inputs[name]}
                typed={typed[terminal.terminal_id]?.[name]}
                onType={(text) => typeInput(terminal.terminal_id, name, text)}
              />
            ))}
            <TerminalInput
              t={t}
              terminalId={terminal.terminal_id}
              name="berth_turnaround_days"
              held={terminal.inputs.berth_turnaround_days}
              typed={typed[terminal.terminal_id]?.berth_turnaround_days}
              onType={(text) => typeInput(terminal.terminal_id, "berth_turnaround_days", text)}
            />
            <LngMilpArrivalDays
              t={t}
              terminalId={terminal.terminal_id}
              held={terminal.inputs.available_arrival_days}
              typed={typedDays[terminal.terminal_id]}
              onType={(text) => typeArrivalDays(terminal.terminal_id, text)}
            />
          </div>
        </fieldset>
      ))}
      {chosenTerminals.length > 0 && (
        <Fold quiet summary={t("quant.lng_milp.voyages")} meta={t("quant.lng_milp.voyages_by_hand")}>
          <div className="decision-assessment-grid">
            {voyages.map((voyage) => {
              const key = voyageKey(cargoId.trim(), voyage);
              const edit = voyageEdits[key] ?? {};
              const name = chosenTerminals.find((terminal) => terminal.terminal_id === voyage.terminalId)?.name;
              const editVoyage = (patch: { days?: string; cost?: string }) =>
                setVoyageEdits((current) => ({ ...current, [key]: { ...current[key], ...patch } }));
              return (
                <span key={key} className="decision-assessment-field" data-milp-voyage={key}>
                  <span className="field-label">
                    {name} · {t(`quant.lng_milp.speed_${voyage.speedMode}`)} ({plainDecimal(voyage.speedKnots, 1)} kn)
                  </span>
                  <label className="field-label" htmlFor={`milp-days-${key}`}>{t("quant.lng_milp.voyage_days")}</label>
                  <input
                    id={`milp-days-${key}`}
                    type="text"
                    inputMode="decimal"
                    value={edit.days ?? String(voyage.voyageDays)}
                    onChange={(e) => editVoyage({ days: e.target.value })}
                  />
                  <label className="field-label" htmlFor={`milp-cost-${key}`}>{t("quant.lng_milp.voyage_cost")}</label>
                  <input
                    id={`milp-cost-${key}`}
                    type="text"
                    inputMode="decimal"
                    value={edit.cost ?? String(voyage.voyageCostEur)}
                    onChange={(e) => editVoyage({ cost: e.target.value })}
                  />
                </span>
              );
            })}
          </div>
        </Fold>
      )}
      <div className="decision-assessment-grid">
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="milp-paste-prices">{t("quant.lng_milp.paste_label")}</label>
          <textarea
            id="milp-paste-prices"
            rows={2}
            placeholder={t("quant.lng_milp.paste_placeholder")}
            value={pasteText}
            onChange={(e) => setPasteText(e.target.value)}
          />
        </span>
      </div>
      <div className="decision-assessment-actions">
        {cargoes.length > 0 && (
          <Button
            variant="quiet"
            size="sm"
            disabled={busy || !effectiveBoardCargoId}
            onClick={() => applyBoardCargo(effectiveBoardCargoId)}
          >
            {t("quant.lng_milp.use_board_cargo")}
          </Button>
        )}
        <Button
          variant="quiet"
          size="sm"
          disabled={busy || !pasteText.trim()}
          onClick={applyPastedHubPrices}
        >
          {t("quant.lng_milp.paste_apply")}
        </Button>
        <Button variant="secondary" disabled={busy} loading={busy} onClick={() => void runMilp()}>
          {t("quant.lng_milp.run")}
        </Button>
      </div>
      {error && <p className="strategy-error" role="alert">{error}</p>}
      {result && (
        <>
          <EvidenceBlock
            ariaLabel={t("quant.lng_milp.title")}
            items={[
              { label: t("quant.lng_milp.net_margin"), value: eur(result.total_portfolio_margin_eur), detail: result.solver_backend },
              {
                label: t("quant.lng_milp.delivered"),
                value: `${displayNumber(Math.round(result.total_delivered_mwh), { maximumFractionDigits: 0 })} MWh`,
                detail: `${t("quant.lng_milp.boil_off")}: ${displayNumber(Math.round(result.total_boil_off_lost_mwh), { maximumFractionDigits: 0 })} MWh`,
              },
              { label: t("quant.lng_milp.demurrage"), value: eur(totalDemurrage(result)), detail: t("quant.common.advisory_only") },
            ]}
          />
          <ManualInputsNote meta={resultMeta} />
          {result.switching_prices.length > 0 && (
            <DataGrid
              id="lng-milp-switching-frontier"
              label={t("quant.lng_milp.switching_table")}
              rows={result.switching_prices}
              rowKey={(row) => `${row.cargo_id}-${row.base_terminal_id}-${row.alternative_terminal_id}-${row.alternative_speed_mode}`}
              density="compact"
              columns={[
                { id: "route", header: t("quant.lng_milp.pair"), rowHeader: true, value: (r) => `${r.base_terminal_id} (${r.base_hub}) -> ${r.alternative_terminal_id} (${r.alternative_hub})` },
                { id: "be_eur", header: t("quant.lng_milp.breakeven_eur"), unit: "EUR/MWh", type: "number", value: (r) => r.switching_spread_eur_mwh, format: (v) => plainDecimal(v as number, 3) },
                { id: "be_usd", header: t("quant.lng_milp.breakeven_usd"), unit: "USD/MMBtu", type: "number", value: (r) => r.switching_price_usd_mmbtu, format: (v) => plainDecimal(v as number, 3) },
                { id: "distance", header: t("quant.lng_milp.distance_to_switch"), unit: "EUR/MWh", type: "number", value: (r) => r.distance_to_switch_eur_mwh, format: (v) => plainDecimal(v as number, 3) },
              ]}
            />
          )}
        </>
      )}
    </details>
  );
}
