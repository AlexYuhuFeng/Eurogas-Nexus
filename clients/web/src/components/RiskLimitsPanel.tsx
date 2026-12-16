import { useCallback, useEffect, useMemo, useState } from "react";
import { useCachedRead } from "@/app/data/readCache";
import { DEAL_LIVE_MS, DEAL_TOPICS, useLiveTopics } from "@/app/hooks/useLive";

import { api, type CreditExposureRowDTO, type MandateUsageRowDTO } from "@/api/client";
import { formatMoney, formatQuantity, splitList } from "@/app/model/riskLimitsModel";
import { FigureProvenance } from "./FigureProvenance";
import { ReportExport } from "./ReportExport";
import { WhyButton } from "./WhyButton";
import { RiskQuantStressSection } from "./RiskQuantStressSection";
import { MethodNote } from "./MethodNote";
import { MarksAsOf, marksRowAttributes } from "./MarksAsOf";
import { DataGrid, Instant, StatusBadge, type DataGridColumn, type StatusTone, UpdatingMark } from "@/components/ui";
import { formatMeasure } from "@/app/time/valueFormat";
import { deskMonthsIn, formatDeliveryMonth } from "@/app/time/timeFormat";
import { useConvertedAmount } from "@/app/time/useConversion";
import { ConvertedValue } from "@/components/ui/ConvertedValue";
import { serverWarningText } from "@/app/warningLabel";
import { useLineageLookup } from "./CommercialWarningList";
import { breachSummary, pctRangeText } from "@/app/model/limitBreaches";

type Translate = (key: string, options?: Record<string, unknown>) => string;

const STATUS_TONE: Record<string, StatusTone> = {
  ok: "ok",
  watch: "watch",
  breach: "breach",
  expired: "breach",
  incomplete: "stale",
};

function LimitBadge({ status, t }: { status: string; t: Translate }) {
  return (
    <StatusBadge tone={STATUS_TONE[status] ?? "neutral"}>
      {t(`limits.status_${status}`)}
    </StatusBadge>
  );
}

function Utilisation({ pct }: { pct: number | null }) {
  if (pct === null) return <span className="muted">-</span>;
  const width = Math.max(0, Math.min(100, pct));
  return (
    <span className="limit-meter" title={formatMeasure("percent", pct)}>
      <span className="limit-meter-bar" style={{ width: `${width}%` }} data-over={pct > 100 ? "true" : undefined} />
      <span className="limit-meter-value">{formatMeasure("percent", pct, { decimals: 0 })}</span>
    </span>
  );
}

/** An amount in another currency than the reader reports in: the converted figure under it. */
function InReportingCurrency({ amount, currency }: { amount: number; currency: string }) {
  const converted = useConvertedAmount({ amount, currency, subject: "limit" });
  return <ConvertedValue converted={converted} mode="line" compact />;
}

/**
 * Credit and mandates: counterparty exposure against approved lines, and each trader's open
 * positions against their mandate. Risk keeps both lines and mandates in the ETRM and they
 * arrive here by import only: nobody edits one here (owner decision, 4 Dec 2026). Everyone in
 * the book sees the utilisation, so a breach is visible to the trader and the desk head at
 * the same time.
 */
export function RiskLimitsPanel({ t }: { t: Translate }) {
  // Kept across task switches (app/data/readCache.ts): the last answer shows at once.
  const creditRead = useCachedRead("/portfolio/credit-exposure", () => api.creditExposure());
  const mandateRead = useCachedRead("/portfolio/mandate-usage", () => api.mandateUsage());
  const credit: CreditExposureRowDTO[] | null = creditRead.data?.data.rows ?? null;
  const mandates: MandateUsageRowDTO[] | null = mandateRead.data?.data.rows ?? null;
  const warnings: string[] = creditRead.data?.meta?.warnings ?? [];
  // When the ETRM import last changed a line or a mandate here.
  const lastImport = [creditRead.data?.data.last_import_at_utc, mandateRead.data?.data.last_import_at_utc]
    .filter((value): value is string => Boolean(value))
    .sort()
    .at(-1) ?? null;
  const booksRead = useCachedRead("/portfolio/books", () => api.tradingBooks());
  const bookNames = useMemo(() => new Map((booksRead.data?.data.books ?? []).map((book) => [book.book_id, book.name])), [booksRead.data]);
  // A captured deal moves exposure and mandate usage: re-read at once (small-desk plan 5).
  const rereadOnDeal = useCallback(() => {
    creditRead.refresh();
    mandateRead.refresh();
  }, [creditRead.refresh, mandateRead.refresh]);
  useLiveTopics(DEAL_TOPICS, rereadOnDeal, { minIntervalMs: DEAL_LIVE_MS });
  const estimate = creditRead.data?.data.estimate_label ?? mandateRead.data?.data.estimate_label ?? null;

  const creditColumns = useMemo<DataGridColumn<CreditExposureRowDTO>[]>(() => [
    {
      id: "counterparty",
      header: t("limits.counterparty"),
      rowHeader: true,
      sortable: true,
      value: (row) => row.counterparty,
      render: (row) => (
        <>
          <strong>{row.counterparty}</strong>{" "}
          <small className="muted">{[row.rating, row.legal_entity, t("limits.legs", { count: row.legs })].filter(Boolean).join(" · ")}</small>{" "}
          <small className="muted" data-limit-basis={row.limit_kind ?? "credit_line"}>{row.valued_at ? t("deskline.limit_valued", { kind: t(`strip.limit_kind.${row.limit_kind ?? "credit_line"}`, { defaultValue: row.limit_kind }), valued_at: t(`strip.valued_at.${row.valued_at}`, { defaultValue: row.valued_at }) }) : t(`strip.limit_kind.${row.limit_kind ?? "credit_line"}`, { defaultValue: row.limit_kind })}</small>
        </>
      ),
    },
    // Each line is in its own currency, so the amounts carry it per row and are not sortable
    // against each other: £31m is not "more" than €4.5m. Utilisation is the comparable figure.
    { id: "limit", header: t("limits.limit"), type: "number", value: (row) => row.limit, format: (_, row) => formatMoney(row.limit, row.currency) },
    { id: "replacement", header: t("limits.replacement"), type: "number", value: (row) => row.replacement_exposure, format: (_, row) => formatMoney(row.replacement_exposure, row.currency) },
    { id: "receivable", header: t("limits.receivable"), type: "number", value: (row) => row.receivable_exposure, format: (_, row) => formatMoney(row.receivable_exposure, row.currency) },
    { id: "collateral", header: t("limits.collateral"), type: "number", value: (row) => row.collateral, format: (_, row) => formatMoney(row.collateral, row.currency) },
    // Tested in the currency the line was approved in (G7); the reporting currency is a second
    // line when it differs, at the latest held ECB rate, named on hover (G3).
    { id: "net", header: t("limits.net"), type: "number", value: (row) => row.net_exposure, render: (row) => <><strong>{formatMoney(row.net_exposure, row.currency)}</strong><InReportingCurrency amount={row.net_exposure} currency={row.currency} /></> },
    { id: "used", header: t("limits.used"), type: "number", sortable: true, value: (row) => row.utilisation_pct, render: (row) => <Utilisation pct={row.utilisation_pct} /> },
    {
      id: "status",
      header: t("limits.status"),
      render: (row) => (
        <span className="limit-status-cell">
          <LimitBadge status={row.status} t={t} />
          {row.status !== "ok" && <WhyButton subject="credit" id={row.counterparty_id} label={row.counterparty} t={t} />}
          {row.unvalued_legs > 0 && <small>{t("limits.unvalued", { count: row.unvalued_legs })}</small>}
          {/* QA-R-07: the marks' day on every line; late or stale in words, the row greyed. */}
          <MarksAsOf row={row} t={t} />
          {(row.open_ended_legs ?? 0) > 0 && (
            <small title={t("limits.open_ended_help")}>{t("limits.open_ended", { count: row.open_ended_legs })}</small>
          )}
          <FigureProvenance provenance={row.provenance} t={t} />
        </span>
      ),
    },
  ], [t]);

  const names = useLineageLookup();
  const mandateColumns = useMemo<DataGridColumn<MandateUsageRowDTO>[]>(() => [
    // Names in words; the principal and the book ids are on hover (owner: no internal ids on screen).
    { id: "trader", header: t("limits.trader"), rowHeader: true, sortable: true, value: (row) => row.name, render: (row) => <strong title={row.trader}>{row.name || row.trader}</strong> },
    {
      id: "scope",
      header: t("limits.scope"),
      render: (row) => {
        const ids = splitList(row.books);
        const names = ids.map((id) => bookNames.get(id) ?? id);
        return <small title={row.books}>{[names.join(", "), row.hubs].filter(Boolean).join(" · ")}</small>;
      },
    },
    { id: "largest", header: t("limits.largest_net"), type: "number", sortable: true, value: (row) => row.largest_net_mwh, render: (row) => <>{formatQuantity(row.largest_net_mwh)} <small className="muted">{deskMonthsIn(row.largest_at)}</small></> },
    { id: "used", header: t("limits.used"), type: "number", sortable: true, value: (row) => row.utilisation_pct, render: (row) => <Utilisation pct={row.utilisation_pct} /> },
    {
      id: "tenor",
      header: t("limits.tenor"),
      render: (row) => <>{row.furthest_month ? formatDeliveryMonth(row.furthest_month) : "–"}{row.max_tenor_months !== null && <small className="muted"> / {t("limits.months", { count: row.max_tenor_months })}</small>}</>,
    },
    {
      id: "hedge",
      header: t("limits.hedge"),
      render: (row) => (
        <>
          {row.hedge_ratio_range ? pctRangeText(row.hedge_ratio_range, t) : "–"}
          {row.hedge_policy && <small className="muted"> / {row.hedge_policy}</small>}
          {row.hedge_room_mwh !== null && <small className="muted"> · {t("limits.hedge_room", { room: formatQuantity(row.hedge_room_mwh) })}</small>}
          {row.instruments !== "any" && <small className="muted"> · {row.instruments}</small>}
        </>
      ),
    },
    {
      id: "status",
      header: t("limits.status"),
      render: (row) => (
        <span className="limit-status-cell">
          <LimitBadge status={row.status} t={t} />
          {row.status !== "ok" && <WhyButton subject="mandate" id={row.mandate_id} label={row.name} t={t} />}
          {row.breaches && <small className="limit-breaches" title={row.breaches}>{breachSummary(row.breach_notes?.length ? row.breach_notes : row.breaches, t, names.resources).join("; ")}</small>}
          {/* A mandate is measured in MWh, not priced: shown only if the server ever dates it. */}
          <MarksAsOf row={row} t={t} quietWhenCurrent />
          <FigureProvenance provenance={row.provenance} t={t} />
        </span>
      ),
    },
  ], [bookNames, names, t]);

  const breaches = [...(credit ?? []), ...(mandates ?? [])].filter((row) => row.status === "breach" || row.status === "expired").length;
  // Ctrl K found a counterparty (B10): its line is marked and scrolled to.
  const [focused, setFocused] = useState<string | null>(() => (typeof window === "undefined" ? null : new URLSearchParams(window.location.search).get("counterparty")));
  useEffect(() => {
    const follow = () => setFocused(new URLSearchParams(window.location.search).get("counterparty"));
    window.addEventListener("popstate", follow);
    return () => window.removeEventListener("popstate", follow);
  }, []);
  useEffect(() => {
    if (!focused || !credit) return;
    document.querySelector(`[data-credit-exposure] tr[data-focused="true"]`)?.scrollIntoView({ block: "center" });
  }, [focused, credit]);

  return (
    <section className="workspace-panel span-3 risk-limits-panel desk-panel" aria-labelledby="risk-limits-title">
      <div className="panel-title-row">
        <h2 id="risk-limits-title">{t("limits.title")}</h2>
        {breaches > 0 && <StatusBadge tone="breach">{t("limits.breaches", { count: breaches })}</StatusBadge>}
        <UpdatingMark active={creditRead.updating || mandateRead.updating} label={t("status.updating")} />
      </div>
      {estimate && <p className="muted" role="status" data-limits-estimate="true">{t("position.estimate")}</p>}

      <div className="panel-title-row">
        <h3>{t("limits.credit_title")}</h3>
        <MethodNote method={credit?.[0]?.method} subject={t("limits.credit_title")} t={t} />
        <ReportExport t={t} path="/portfolio/credit-exposure" />
      </div>
      {credit && credit.length === 0 && <p className="muted">{t("limits.credit_empty")}</p>}
      {credit && credit.length > 0 && (
        <DataGrid
          id="credit-exposure"
          label={t("limits.credit_title")}
          columns={creditColumns}
          rows={credit}
          rowKey={(row) => row.counterparty_id}
          defaultSort={{ columnId: "used", direction: "descending" }}
          rowAttributes={(row) => ({ "data-status": row.status, "data-focused": focused && row.counterparty === focused ? "true" : undefined, ...marksRowAttributes(row) })}
          tableAttributes={{ "data-credit-exposure": "true" }}
        />
      )}

      <div className="panel-title-row">
        <h3>{t("limits.mandate_title")}</h3>
        <MethodNote method={mandates?.[0]?.method} subject={t("limits.mandate_title")} t={t} />
        <ReportExport t={t} path="/portfolio/mandate-usage" />
      </div>
      {mandates && mandates.length === 0 && <p className="muted">{t("limits.mandate_empty")}</p>}
      {mandates && mandates.length > 0 && (
        <DataGrid
          id="mandate-usage"
          label={t("limits.mandate_title")}
          columns={mandateColumns}
          rows={mandates}
          rowKey={(row) => row.mandate_id}
          defaultSort={{ columnId: "used", direction: "descending" }}
          rowAttributes={(row) => ({ "data-status": row.status, ...marksRowAttributes(row) })}
          tableAttributes={{ "data-mandate-usage": "true" }}
        />
      )}
      {warnings.length > 0 && (
        <details className="limit-warnings">
          <summary>{t("limits.notes", { count: warnings.length })}</summary>
          <ul>{warnings.map((warning) => <li key={warning}>{serverWarningText(warning, t)}</li>)}</ul>
        </details>
      )}

      <RiskQuantStressSection t={t} />

      <p className="limit-actions muted" data-limits-source="etrm">
        {t("limits.from_etrm")}{" "}
        {lastImport ? <Instant value={lastImport} date="always" prefix={t("limits.last_import")} /> : t("limits.no_import_yet")}
      </p>
    </section>
  );
}
