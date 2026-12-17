import { useState } from "react";
import { valueStorageExtrinsic } from "@/api/client";
import type { StorageExtrinsicResultDTO } from "@/api/quantApi";
import { displayNumber } from "@/app/time/displayTime";
import { Button, DataGrid, EvidenceBlock } from "@/components/ui";
import type { StorageDispatchDraft } from "@/app/model/optimizationAssessmentModel";

type Translate = (key: string, options?: Record<string, unknown>) => string;

interface StorageExtrinsicSectionProps {
  readonly t: Translate;
  readonly draft: StorageDispatchDraft;
  readonly canRun: boolean;
}

function parseFinite(raw: string): number | null {
  const value = Number(raw.trim());
  return Number.isFinite(value) ? value : null;
}

function money(value: number | null | undefined, currency: string): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  const sign = value > 0 ? "+" : "";
  return `${sign}${displayNumber(Math.round(value), { maximumFractionDigits: 0 })} ${currency}`;
}

/**
 * Collapsible Storage Extrinsic Valuation & Greeks drawer inside `StorageDispatchPanel`.
 * Calls `POST /api/optimization/storage-extrinsic` using the facility & periods on the panel.
 * Advisory only (`AGENTS.md` Rule 8).
 */
export function StorageExtrinsicSection({ t, draft, canRun }: StorageExtrinsicSectionProps) {
  const [sigmaShort, setSigmaShort] = useState("0.45");
  const [sigmaLong, setSigmaLong] = useState("0.18");
  const [paths, setPaths] = useState("40");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<StorageExtrinsicResultDTO | null>(null);

  async function runExtrinsic(): Promise<void> {
    const f = draft.facility;
    const init = parseFinite(f.initialInventory);
    const minInv = parseFinite(f.minimumInventory);
    const maxInv = parseFinite(f.maximumInventory);
    const maxInj = parseFinite(f.maximumInjection);
    const maxWd = parseFinite(f.maximumWithdrawal);
    const injCost = parseFinite(f.injectionCost);
    const wdCost = parseFinite(f.withdrawalCost);
    const injEff = parseFinite(f.injectionEfficiency) ?? 1.0;
    const wdEff = parseFinite(f.withdrawalEfficiency) ?? 1.0;
    const termInv = parseFinite(f.terminalInventory) ?? 0;
    const sigS = parseFinite(sigmaShort);
    const sigL = parseFinite(sigmaLong);
    const nPaths = parseFinite(paths);

    if (
      init === null ||
      minInv === null ||
      maxInv === null ||
      maxInj === null ||
      maxWd === null ||
      injCost === null ||
      wdCost === null ||
      sigS === null ||
      sigL === null ||
      nPaths === null
    ) {
      setError(t("quant.extrinsic.invalid_inputs"));
      return;
    }

    const periods = draft.periods
      .map((period, idx) => {
        const px = parseFinite(period.marketPrice);
        if (px === null) return null;
        return {
          period_id: period.periodId.trim() || `P${idx + 1}`,
          market_price_gbp_mwh: px,
        };
      })
      .filter((row): row is NonNullable<typeof row> => row !== null);

    if (periods.length < 2) {
      setError(t("quant.extrinsic.need_periods"));
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const clampedPaths = Math.max(16, Math.min(256, Math.round(nPaths)));
      const response = await valueStorageExtrinsic({
        facility: {
          initial_inventory_mwh: init,
          minimum_inventory_mwh: minInv,
          maximum_inventory_mwh: maxInv,
          maximum_injection_mwh: maxInj,
          maximum_withdrawal_mwh: maxWd,
          injection_cost_gbp_mwh: injCost,
          withdrawal_cost_gbp_mwh: wdCost,
          injection_efficiency: injEff,
          withdrawal_efficiency: wdEff,
          terminal_inventory_mwh: termInv,
        },
        periods,
        curve_params: {
          short_vol: sigS,
          long_vol: sigL,
        },
        lsmc_paths: clampedPaths,
        rolling_intrinsic_paths: Math.min(64, clampedPaths),
        seed: 42,
      });
      setResult(response.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("quant.common.request_failed"));
    } finally {
      setBusy(false);
    }
  }

  const currency = result?.currency ?? "GBP";
  const hedgeRows = result?.delta_hedge_mwh ?? [];

  return (
    <section className="workspace-panel span-3" data-quant-panel="storage-extrinsic">
      <details>
        <summary>{t("quant.extrinsic.title")}</summary>
        <p className="muted">{t("quant.extrinsic.note")}</p>
        <div className="decision-assessment-grid">
          <span className="decision-assessment-field">
            <label className="field-label" htmlFor="extrinsic-sigma-short">{t("quant.extrinsic.sigma_short")}</label>
            <input id="extrinsic-sigma-short" type="text" inputMode="decimal" value={sigmaShort} onChange={(e) => setSigmaShort(e.target.value)} />
          </span>
          <span className="decision-assessment-field">
            <label className="field-label" htmlFor="extrinsic-sigma-long">{t("quant.extrinsic.sigma_long")}</label>
            <input id="extrinsic-sigma-long" type="text" inputMode="decimal" value={sigmaLong} onChange={(e) => setSigmaLong(e.target.value)} />
          </span>
          <span className="decision-assessment-field">
            <label className="field-label" htmlFor="extrinsic-paths">{t("quant.extrinsic.paths")}</label>
            <input id="extrinsic-paths" type="text" inputMode="numeric" value={paths} onChange={(e) => setPaths(e.target.value)} />
          </span>
        </div>
        <div className="decision-assessment-actions">
          <Button variant="secondary" disabled={!canRun || busy} loading={busy} onClick={() => void runExtrinsic()}>
            {t("quant.extrinsic.run")}
          </Button>
        </div>
        {error && <p className="strategy-error" role="alert">{error}</p>}
        {result && (
          <>
            <EvidenceBlock
              ariaLabel={t("quant.extrinsic.title")}
              items={[
                { label: t("quant.extrinsic.intrinsic"), value: money(result.intrinsic_value_gbp, currency), detail: t("quant.extrinsic.intrinsic_help") },
                { label: t("quant.extrinsic.rolling_intrinsic"), value: money(result.rolling_intrinsic_value_gbp, currency), detail: t("quant.extrinsic.ri_help") },
                { label: t("quant.extrinsic.lsmc"), value: money(result.lsmc_total_value_gbp, currency), detail: t("quant.extrinsic.lsmc_help") },
                { label: t("quant.extrinsic.extrinsic_premium"), value: money(result.extrinsic_rolling_intrinsic_gbp, currency), detail: t("quant.common.advisory_only") },
              ]}
            />
            {hedgeRows.length > 0 && (
              <DataGrid
                id="storage-extrinsic-delta-hedge"
                label={t("quant.extrinsic.hedge_table")}
                rows={hedgeRows}
                rowKey={(row) => row.period_id}
                density="compact"
                columns={[
                  { id: "period", header: t("decision.dispatch.period_id"), rowHeader: true, value: (r) => r.period_id },
                  { id: "net_sell", header: t("quant.extrinsic.net_sell"), unit: "MWh", type: "number", value: (r) => r.net_sell_mwh, format: (v) => displayNumber(Math.round(v as number), { maximumFractionDigits: 0 }) },
                ]}
              />
            )}
          </>
        )}
      </details>
    </section>
  );
}
