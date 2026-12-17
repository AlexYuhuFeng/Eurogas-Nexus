import { useState } from "react";
import { optimizeLngFleetMilp } from "@/api/client";
import type { LngMilpOptimizeResultDTO } from "@/api/quantApi";
import { extractHubPrices } from "@/app/model/curvePaste";
import { displayNumber } from "@/app/time/displayTime";
import { plainDecimal } from "@/app/time/valueFormat";
import { Button, DataGrid, EvidenceBlock } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface LngMilpBoardCargoSummary {
  readonly cargo_id: string;
  readonly delivered_mwh: number | null;
}

interface LngMilpFrontierSectionProps {
  readonly t: Translate;
  readonly cargoes?: readonly LngMilpBoardCargoSummary[];
}

function num(raw: string): number | null {
  const value = Number(raw.trim());
  return Number.isFinite(value) ? value : null;
}

function eur(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const sign = value > 0 ? "+" : "";
  return `${sign}${displayNumber(Math.round(value), { maximumFractionDigits: 0 })} EUR`;
}

/**
 * Collapsible LNG Multi-Cargo Fleet MILP & Switching Price Frontier drawer inside `CargoBoard`.
 * Calls `POST /api/lng/milp/optimize` on explicit trader-supplied cargo & terminal inputs.
 * Advisory only (`AGENTS.md` Rule 8).
 */
/** The backend states demurrage per assignment; the board shows their sum. */
function totalDemurrage(result: LngMilpOptimizeResultDTO): number {
  return result.assignments.reduce((sum, row) => sum + row.demurrage_cost_eur, 0);
}

export function LngMilpFrontierSection({ t, cargoes = [] }: LngMilpFrontierSectionProps) {
  const [selectedBoardCargoId, setSelectedBoardCargoId] = useState("");
  const [cargoId, setCargoId] = useState("CARGO-1");
  const [loadedMwh, setLoadedMwh] = useState("1000000");
  const [ttfPrice, setTtfPrice] = useState("");
  const [nbpPrice, setNbpPrice] = useState("");
  const [pasteText, setPasteText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<LngMilpOptimizeResultDTO | null>(null);

  const effectiveBoardCargoId =
    selectedBoardCargoId && cargoes.some((item) => item.cargo_id === selectedBoardCargoId)
      ? selectedBoardCargoId
      : (cargoes[0]?.cargo_id ?? "");

  function applyBoardCargo(targetCargoId: string): void {
    const chosen = cargoes.find((item) => item.cargo_id === targetCargoId);
    if (!chosen) return;
    setCargoId(chosen.cargo_id);
    if (chosen.delivered_mwh !== null && Number.isFinite(chosen.delivered_mwh) && chosen.delivered_mwh > 0) {
      setLoadedMwh(plainDecimal(Math.round(chosen.delivered_mwh), 0));
    }
    setError(null);
  }

  function applyPastedHubPrices(): void {
    const parsed = extractHubPrices(pasteText);
    const nextTtf = parsed.pricesByHub.TTF;
    const nextNbp = parsed.pricesByHub.NBP;
    if (!nextTtf && !nextNbp) {
      setError(parsed.errors[0] ?? t("quant.lng_milp.paste_missing_hubs"));
      return;
    }
    if (nextTtf) setTtfPrice(nextTtf);
    if (nextNbp) setNbpPrice(nextNbp);
    setPasteText("");
    setError(null);
  }

  async function runMilp(): Promise<void> {
    const vol = num(loadedMwh);
    const pTtf = num(ttfPrice);
    const pNbp = num(nbpPrice);
    if (!cargoId.trim() || vol === null || vol <= 0 || pTtf === null || pNbp === null) {
      setError(t("quant.lng_milp.enter_prices"));
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const response = await optimizeLngFleetMilp({
        cargoes: [
          {
            cargo_id: cargoId.trim(),
            loaded_volume_mwh: vol,
            boil_off_rate_per_day: 0.0012,
            charter_rate_eur_per_day: 65000,
            demurrage_rate_eur_per_day: 75000,
          },
        ],
        terminals: [
          {
            terminal_id: "GATE",
            hub: "TTF",
            hub_price_eur_mwh: pTtf,
            regas_tariff_eur_mwh: 0.55,
            tank_capacity_mwh: 3000000,
            max_sendout_mwh_per_day: 250000,
          },
          {
            terminal_id: "ISLE_OF_GRAIN",
            hub: "NBP",
            hub_price_eur_mwh: pNbp,
            regas_tariff_eur_mwh: 0.65,
            tank_capacity_mwh: 3000000,
            max_sendout_mwh_per_day: 250000,
          },
        ],
        voyage_options: [
          { cargo_id: cargoId.trim(), terminal_id: "GATE", speed_knots: 16.0, sailing_days: 14, arrival_day: 14, fuel_cost_eur: 420000, port_fee_eur: 110000 },
          { cargo_id: cargoId.trim(), terminal_id: "GATE", speed_knots: 18.5, sailing_days: 12, arrival_day: 12, fuel_cost_eur: 540000, port_fee_eur: 110000 },
          { cargo_id: cargoId.trim(), terminal_id: "ISLE_OF_GRAIN", speed_knots: 16.0, sailing_days: 13, arrival_day: 13, fuel_cost_eur: 400000, port_fee_eur: 125000 },
        ],
        horizon_days: 28,
      });
      setResult(response.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("quant.common.request_failed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="limit-warnings" data-quant-panel="lng-milp-frontier">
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
          <input id="milp-loaded-mwh" type="text" inputMode="decimal" value={loadedMwh} onChange={(e) => setLoadedMwh(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="milp-ttf-price">{t("quant.lng_milp.ttf_price")}</label>
          <input id="milp-ttf-price" type="text" inputMode="decimal" placeholder="EUR/MWh" value={ttfPrice} onChange={(e) => setTtfPrice(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="milp-nbp-price">{t("quant.lng_milp.nbp_price")}</label>
          <input id="milp-nbp-price" type="text" inputMode="decimal" placeholder="EUR/MWh" value={nbpPrice} onChange={(e) => setNbpPrice(e.target.value)} />
        </span>
      </div>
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
