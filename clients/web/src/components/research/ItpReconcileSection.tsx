import { useState } from "react";
import { reconcileItpFlows } from "@/api/client";
import type { ItpReconcileResultDTO } from "@/api/quantApi";
import { displayNumber } from "@/app/time/displayTime";
import { plainDecimal } from "@/app/time/valueFormat";
import { Button, DataGrid, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface ItpLandingFlowSummary {
  readonly code: string;
  readonly name: string;
  readonly flow_7d_gwh_d: number | null;
}

interface ItpReconcileSectionProps {
  readonly t: Translate;
  readonly landings?: readonly ItpLandingFlowSummary[];
}

function num(raw: string): number | null {
  const value = Number(raw.trim());
  return Number.isFinite(value) && value >= 0 ? value : null;
}

/**
 * Collapsible Cross-Border ITP Bilateral Flow Reconciliation drawer inside `FlowsPanel`.
 * Calls `POST /api/fundamentals/itp-reconcile` to compare upstream vs. downstream TSO reports.
 * Advisory only (`AGENTS.md` Rule 8).
 */
export function ItpReconcileSection({ t, landings = [] }: ItpReconcileSectionProps) {
  const liveLandings = landings.filter(
    (item): item is ItpLandingFlowSummary & { readonly flow_7d_gwh_d: number } =>
      item.flow_7d_gwh_d !== null && Number.isFinite(item.flow_7d_gwh_d) && item.flow_7d_gwh_d >= 0,
  );
  const [selectedLandingCode, setSelectedLandingCode] = useState("");
  const [gasDay, setGasDay] = useState("2026-11-15");
  const [upstreamFlow, setUpstreamFlow] = useState("");
  const [downstreamFlow, setDownstreamFlow] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ItpReconcileResultDTO | null>(null);

  const effectiveLandingCode =
    selectedLandingCode && liveLandings.some((item) => item.code === selectedLandingCode)
      ? selectedLandingCode
      : (liveLandings[0]?.code ?? "");

  function loadSelectedLandingFlow(code: string): void {
    const chosen = liveLandings.find((item) => item.code === code);
    if (!chosen) return;
    setUpstreamFlow(plainDecimal(chosen.flow_7d_gwh_d, 2));
    setError(null);
  }

  async function runReconcile(): Promise<void> {
    const up = num(upstreamFlow);
    const down = num(downstreamFlow);
    if (!gasDay.trim() || up === null || down === null) {
      setError(t("quant.itp.enter_flows"));
      return;
    }

    setBusy(true);
    setError(null);
    try {
      const response = await reconcileItpFlows({
        edges: [
          {
            edge_id: "no_de_dornum",
            display_name: "Norway -> Dornum / Emden",
            from_zone: "NORWAY",
            to_zone: "THE",
            gas_quality: "H_GAS",
            corridor: "NORWAY",
            strategy: "mean",
            channels: [
              { point_key: "ITP-DORNUM", operator_key: "GASSCO", direction_key: "exit" },
              { point_key: "ITP-DORNUM", operator_key: "GASCADE", direction_key: "entry" },
            ],
            max_discrepancy_pct: 5.0,
          },
        ],
        records: [
          { point_key: "ITP-DORNUM", operator_key: "GASSCO", direction_key: "exit", gas_day: gasDay.trim(), value_gwh_d: up },
          { point_key: "ITP-DORNUM", operator_key: "GASCADE", direction_key: "entry", gas_day: gasDay.trim(), value_gwh_d: down },
        ],
      });
      setResult(response.data);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("quant.common.request_failed"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <details className="limit-warnings" data-quant-panel="itp-reconcile">
      <summary>{t("quant.itp.title")}</summary>
      <p className="muted">{t("quant.itp.note")}</p>
      {liveLandings.length > 0 && (
        <div className="decision-assessment-grid">
          <span className="decision-assessment-field">
            <label className="field-label" htmlFor="itp-landing-source">{t("quant.itp.landing_source")}</label>
            <select
              id="itp-landing-source"
              value={effectiveLandingCode}
              onChange={(e) => setSelectedLandingCode(e.target.value)}
            >
              {liveLandings.map((item) => (
                <option key={item.code} value={item.code}>
                  {item.name} ({displayNumber(item.flow_7d_gwh_d, { maximumFractionDigits: 1 })} GWh/d)
                </option>
              ))}
            </select>
          </span>
        </div>
      )}
      <div className="decision-assessment-grid">
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="itp-gas-day">{t("quant.itp.gas_day")}</label>
          <input id="itp-gas-day" type="text" value={gasDay} onChange={(e) => setGasDay(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="itp-upstream">{t("quant.itp.upstream_flow")}</label>
          <input id="itp-upstream" type="text" inputMode="decimal" placeholder="GWh/d" value={upstreamFlow} onChange={(e) => setUpstreamFlow(e.target.value)} />
        </span>
        <span className="decision-assessment-field">
          <label className="field-label" htmlFor="itp-downstream">{t("quant.itp.downstream_flow")}</label>
          <input id="itp-downstream" type="text" inputMode="decimal" placeholder="GWh/d" value={downstreamFlow} onChange={(e) => setDownstreamFlow(e.target.value)} />
        </span>
      </div>
      <div className="decision-assessment-actions">
        {liveLandings.length > 0 && (
          <Button
            variant="quiet"
            size="sm"
            disabled={busy || !effectiveLandingCode}
            onClick={() => loadSelectedLandingFlow(effectiveLandingCode)}
          >
            {t("quant.itp.load_landing_flow")}
          </Button>
        )}
        <Button variant="secondary" disabled={busy} loading={busy} onClick={() => void runReconcile()}>
          {t("quant.itp.run")}
        </Button>
      </div>
      {error && <p className="strategy-error" role="alert">{error}</p>}
      {result && result.reconciled_days.length > 0 && (
        <DataGrid
          id="itp-reconciled-edges"
          label={t("quant.itp.table")}
          rows={result.reconciled_days}
          rowKey={(row) => `${row.edge_id}-${row.gas_day}`}
          density="compact"
          columns={[
            { id: "edge", header: t("quant.itp.edge"), rowHeader: true, value: (r) => r.display_name },
            { id: "reconciled", header: t("quant.itp.reconciled_gwh"), unit: "GWh/d", type: "number", value: (r) => r.reconciled_gwh_d, format: (v) => (v == null ? "–" : plainDecimal(v as number, 2)) },
            { id: "diff", header: t("quant.itp.discrepancy_pct"), unit: "%", type: "number", value: (r) => r.bilateral_discrepancy_pct, format: (v) => (v == null ? "–" : `${plainDecimal(v as number, 2)}%`) },
            {
              id: "alert",
              header: t("limits.status"),
              value: (r) => (r.discrepancy_alert ? "alert" : "ok"),
              render: (r) => (
                <StatusBadge tone={r.discrepancy_alert ? "breach" : "ok"}>
                  {r.discrepancy_alert ? t("quant.itp.discrepancy_alert") : t("quant.itp.matched")}
                </StatusBadge>
              ),
            },
          ]}
        />
      )}
    </details>
  );
}
