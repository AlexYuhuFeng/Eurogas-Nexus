import { useState } from "react";
import { computeMarginStress, computePnlExplain } from "@/api/client";
import type { MarginStressResultDTO, PnlExplainResultDTO } from "@/api/quantApi";
import { displayNumber } from "@/app/time/displayTime";
import { plainDecimal } from "@/app/time/valueFormat";
import { Button, DataGrid, EvidenceBlock, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

interface RiskQuantStressSectionProps {
  readonly t: Translate;
}

function num(raw: string): number | null {
  const value = Number(raw.trim());
  return Number.isFinite(value) ? value : null;
}

function signedMoney(value: number | null | undefined, currency: string): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const sign = value > 0 ? "+" : "";
  return `${sign}${displayNumber(Math.round(value), { maximumFractionDigits: 0 })} ${currency}`;
}

/**
 * Collapsible P&L Attribution (`POST /api/portfolio/pnl-explain`) and CCP Margin Stress
 * (`POST /api/portfolio/margin-stress`) drawer inside `RiskLimitsPanel`.
 * Advisory only (`AGENTS.md` Rule 8).
 */
export function RiskQuantStressSection({ t }: RiskQuantStressSectionProps) {
  const [hub, setHub] = useState("TTF");
  const [tenor, setTenor] = useState("2026-12");
  const [netMwh, setNetMwh] = useState("-100000");
  const [priorPrice, setPriorPrice] = useState("");
  const [todayPrice, setTodayPrice] = useState("");
  const [postedCollateral, setPostedCollateral] = useState("250000");
  const [availableLiquidity, setAvailableLiquidity] = useState("1500000");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pnl, setPnl] = useState<PnlExplainResultDTO | null>(null);
  const [margin, setMargin] = useState<MarginStressResultDTO | null>(null);

  async function runRiskAnalytics(): Promise<void> {
    const qty = num(netMwh);
    const p0 = num(priorPrice);
    const p1 = num(todayPrice);
    const coll = num(postedCollateral);
    const liq = num(availableLiquidity);
    if (!hub.trim() || !tenor.trim() || qty === null || p0 === null || p1 === null || coll === null || liq === null) {
      setError(t("quant.risk.enter_inputs"));
      return;
    }

    const curveKey = `${hub.trim().toUpperCase()}:${tenor.trim()}`;
    setBusy(true);
    setError(null);
    try {
      const [pnlRes, marginRes] = await Promise.all([
        computePnlExplain({
          reporting_currency: "EUR",
          prior_positions: [{ hub: hub.trim().toUpperCase(), tenor: tenor.trim(), net_mwh: qty, currency: "EUR" }],
          prior_prices: { [curveKey]: p0 },
          today_prices: { [curveKey]: p1 },
        }),
        computeMarginStress({
          reporting_currency: "EUR",
          positions: [{ ccp: "ICE_CLEAR_EUROPE", hub: hub.trim().toUpperCase(), tenor: tenor.trim(), net_mwh: qty, mark_price: p1 }],
          posted_collateral: coll,
          available_liquidity: liq,
        }),
      ]);
      setPnl(pnlRes.data);
      setMargin(marginRes.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("quant.common.request_failed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="limit-warnings" data-quant-panel="risk-pnl-margin-stress">
      <summary>
        {t("quant.risk.title")}{" "}
        <StatusBadge tone="info">{t("quant.risk.etrm_boundary_badge")}</StatusBadge>
      </summary>
      <p className="muted">{t("quant.risk.note")}</p>
      <div className="decision-assessment-grid">
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-hub">{t("quant.risk.hub")}</label>
          <input id="risk-quant-hub" type="text" value={hub} onChange={(e) => setHub(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-tenor">{t("quant.risk.tenor")}</label>
          <input id="risk-quant-tenor" type="text" value={tenor} onChange={(e) => setTenor(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-qty">{t("quant.risk.net_mwh")}</label>
          <input id="risk-quant-qty" type="text" inputMode="decimal" value={netMwh} onChange={(e) => setNetMwh(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-prior">{t("quant.risk.prior_price")}</label>
          <input id="risk-quant-prior" type="text" inputMode="decimal" placeholder="EUR/MWh" value={priorPrice} onChange={(e) => setPriorPrice(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-today">{t("quant.risk.today_price")}</label>
          <input id="risk-quant-today" type="text" inputMode="decimal" placeholder="EUR/MWh" value={todayPrice} onChange={(e) => setTodayPrice(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-coll">{t("quant.risk.posted_collateral")}</label>
          <input id="risk-quant-coll" type="text" inputMode="decimal" value={postedCollateral} onChange={(e) => setPostedCollateral(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="risk-quant-liq">{t("quant.risk.available_liquidity")}</label>
          <input id="risk-quant-liq" type="text" inputMode="decimal" value={availableLiquidity} onChange={(e) => setAvailableLiquidity(e.target.value)} />
        </span>
      </div>
      <div className="decision-assessment-actions">
        <Button variant="secondary" disabled={busy} loading={busy} onClick={() => void runRiskAnalytics()}>
          {t("quant.risk.run")}
        </Button>
      </div>
      {error && <p className="strategy-error" role="alert">{error}</p>}
      {pnl && (
        <EvidenceBlock
          ariaLabel={t("quant.risk.pnl_title")}
          items={[
            { label: t("quant.risk.curve_parallel"), value: signedMoney(pnl.curve_parallel_pnl, pnl.reporting_currency), detail: t("quant.risk.curve_total") },
            { label: t("quant.risk.curve_slope"), value: signedMoney(pnl.curve_slope_pnl, pnl.reporting_currency), detail: t("quant.risk.curve_total") },
            { label: t("quant.risk.explained_total"), value: signedMoney(pnl.explained_total_pnl, pnl.reporting_currency), detail: t("quant.common.advisory_only") },
          ]}
        />
      )}
      {margin && margin.scenarios.length > 0 && (
        <DataGrid
          id="risk-margin-stress-scenarios"
          label={t("quant.risk.margin_table")}
          rows={margin.scenarios}
          rowKey={(row) => row.scenario}
          density="compact"
          columns={[
            { id: "scenario", header: t("quant.risk.scenario"), rowHeader: true, value: (r) => r.scenario },
            { id: "shock", header: t("quant.risk.shock_pct"), type: "number", value: (r) => r.price_shock_pct * 100, format: (v) => `${plainDecimal(v as number, 0)}%` },
            { id: "im", header: t("quant.risk.stressed_im"), unit: margin.reporting_currency, type: "number", value: (r) => r.stressed_im, format: (v) => displayNumber(Math.round(v as number), { maximumFractionDigits: 0 }) },
            { id: "call", header: t("quant.risk.net_cash_call"), unit: margin.reporting_currency, type: "number", value: (r) => r.net_cash_call, format: (v) => displayNumber(Math.round(v as number), { maximumFractionDigits: 0 }) },
            {
              id: "status",
              header: t("limits.status"),
              value: (r) => r.status,
              render: (r) => (
                <StatusBadge tone={r.status === "LIQUIDITY_BREACH" ? "breach" : r.status === "MARGIN_CALL" ? "watch" : "ok"}>
                  {r.status}
                </StatusBadge>
              ),
            },
          ]}
        />
      )}
    </details>
  );
}
