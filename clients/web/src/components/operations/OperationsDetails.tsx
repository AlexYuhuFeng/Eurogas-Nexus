/** The operations screen's detail panes: a line, a mismatch, a renomination and a cargo. */

import { useState } from "react";
import {
  api,
  type CargoPlanDTO,
  type MarketQuoteDTO,
  type OperationsHubDTO,
  type OperationsRowDTO,
  type OperationsTimelineDTO,
} from "@/api/client";
import { readKey, useCachedRead } from "@/app/data/readCache";
import {
  cellWord,
  hubZone,
  hubZoneOn,
  lineFigures,
  mismatchActions,
  moneyText,
  quantityText,
  wordTone,
} from "@/app/model/operationsModel";
import { formatMeasure } from "@/app/time/valueFormat";
import {
  clockText,
  countdown,
  zonedClock,
  type CountdownWords,
} from "@/components/ui/countdownModel";
import { Button, NoSource, useCountdownWords } from "@/components/ui";
import { useSimulatedPills } from "@/components/ui/SimulatedScope";
import { useApiStore } from "@/stores/api";
import { Translate, deskDay } from "./operationsShared";
import {
  ErrLine,
  SimTag,
  basisText,
  mismatchText,
} from "./OperationsTables";


export function LineDetail({ data, hub, row, nowMs, t, words, canRecord, onRecorded }: { data: OperationsTimelineDTO; hub: OperationsHubDTO; row: OperationsRowDTO; nowMs: number; t: Translate; words: CountdownWords; canRecord: boolean; onRecorded: () => void }) {
  const pills = useSimulatedPills();
  const zone = hubZone(hub.hub);
  const tracked = new Set(data.days.filter((day) => day.tracked).map((day) => day.gas_day));
  const shownDays = data.days.filter((day) => row.days[day.gas_day]);
  const mismatches = shownDays.filter((day) => tracked.has(day.gas_day) && lineFigures(row.days[day.gas_day]).overTolerance);
  const renominable = row.whose !== "owner" && shownDays.some((day) => tracked.has(day.gas_day) && row.days[day.gas_day].status);
  return (
    <div className="ops-line-detail">
      {row.whose === "owner" ? <p className="ops-gap" data-ops-owner-note="">{t("ops.owner.title")}</p> : null}
      {mismatches.map((day) => (
        <MismatchBlock key={day.gas_day} hub={hub} row={row} gasDay={day.gas_day} t={t} canRecord={canRecord} onRecorded={onRecorded} />
      ))}
      <div className="ops-detail-scroll" tabIndex={0} role="region" aria-label={row.label}>
        <table className="ops-detail-table" data-ops-line-detail="">
          <colgroup>
            <col className="ops-col-day" />
            <col className="ops-col-qty" />
            <col className="ops-col-qty" />
            <col />
            <col className="ops-col-next" />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">{t("ops.detail.day")}</th>
              <th scope="col" className="ops-num">{t("ops.detail.expected", { unit: hub.unit })}</th>
              <th scope="col" className="ops-num">{t("ops.detail.agent", { unit: hub.unit })}</th>
              <th scope="col">{t("ops.detail.status")}</th>
              <th scope="col">{t("ops.detail.next")}</th>
            </tr>
          </thead>
          <tbody>
            {shownDays.map((day) => {
              const cell = row.days[day.gas_day];
              const word = row.whose === "owner" ? "owner" : cellWord(cell, tracked.has(day.gas_day));
              const status = cell.status;
              const figures = lineFigures(cell);
              const deadline = status?.deadline ? countdown(status.deadline.at_utc, nowMs, zone, words) : null;
              return (
                <tr key={day.gas_day} data-mismatch={figures.overTolerance ? "true" : undefined}>
                  <th scope="row" className="ops-detail-day">{deskDay(day.gas_day, true)}</th>
                  <td className="ops-num">{quantityText(cell.quantity.value, hub.unit)}{cell.simulated && pills ? <SimTag t={t} /> : null}</td>
                  <td className={`ops-num${figures.overTolerance ? " ops-tone-attn" : ""}`}>{figures.nominated === null ? <span className="nx-quiet">–</span> : quantityText(figures.nominated, hub.unit, false)}</td>
                  <td>
                    <span className={`ops-tone-${wordTone(word)}`}>{t(`ops.word.${word}`)}</span>
                    {status?.origin === "manual" && status.by && status.at_utc ? <span className="nx-meta"> · {t("ops.sheet.by", { by: status.by, at: clockText(Date.parse(status.at_utc), nowMs, zone, words) })}</span> : null}
                    {status?.origin === "import" && status.at_utc ? <span className="nx-meta"> · {status.by ? t("ops.sheet.by_import", { by: status.by, at: clockText(Date.parse(status.at_utc), nowMs, zone, words) }) : t("ops.sheet.by_agent", { at: clockText(Date.parse(status.at_utc), nowMs, zone, words) })}</span> : null}
                    <span className="nx-meta ops-detail-basis" data-ops-basis={figures.basis}>{basisText(cell, t)}</span>
                  </td>
                  {/* A passed cut-off names its zone ("passed 14:00 CET"), never a bare clock (T12). */}
                  <td className="ops-detail-next">{deadline ? (deadline.past ? <span className="ops-nowrap">{words.passed(deadline.at)}</span> : <><span className="ops-nowrap">{t("ops.deadline.by", { at: deadline.at })}</span> · <span className="ops-nowrap" data-ops-left="">{deadline.left}</span></>) : "–"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {renominable && canRecord ? <RenominationForm hub={hub} row={row} data={data} nowMs={nowMs} t={t} onRecorded={onRecorded} /> : null}
    </div>
  );
}

/** A day's mismatch in the drawer: both numbers and the three things to do (review 2, T1). */
export function MismatchBlock({ hub, row, gasDay, t, canRecord, onRecorded }: { hub: OperationsHubDTO; row: OperationsRowDTO; gasDay: string; t: Translate; canRecord: boolean; onRecorded: () => void }) {
  const cell = row.days[gasDay];
  const figures = lineFigures(cell);
  const actions = mismatchActions(cell);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const status = cell.status;
  if (!status || figures.nominated === null) return null;
  const step = status.step === "lng_send_out" ? "lng_send_out" : status.step === "renomination" ? "renomination" : "nomination";
  const nominated = quantityText(figures.nominated, hub.unit, false);
  const expected = quantityText(figures.expected, hub.unit, false);
  const record = async (action: "reinstruct" | "query" | "accept") => {
    setBusy(true);
    setMessage(null);
    try {
      // Accepting records the agent's own quantity; querying keeps it; re-instructing records
      // the expected quantity as sent again. The agent's figure is never overwritten.
      const body = action === "accept"
        ? { status: "confirmed", quantity_mwh: Math.abs(status.nominated?.mwh ?? 0), note: "agent's quantity accepted" }
        : action === "query"
          ? { status: "mismatch_queried", quantity_mwh: null, note: "agent queried about the quantity" }
          : { status: "sent", quantity_mwh: Math.abs(status.expected?.mwh ?? cell.quantity.mwh), note: "re-instructed at the expected quantity" };
      await api.recordGasDayStatus({ gas_day: gasDay, line_ref: cell.ref, step, ...body });
      setMessage(t("ops.mismatch.recorded", { what: t(`ops.mismatch.${action}`, { quantity: action === "accept" ? nominated : expected }) }));
      onRecorded();
    } catch (error) {
      setMessage(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ops-mismatch" data-ops-mismatch={gasDay} role="group" aria-label={t("ops.mismatch.title", { nominated, expected, unit: hub.unit })}>
      <p className="ops-tone-attn"><strong>{deskDay(gasDay, true)}: {t("ops.mismatch.title", { nominated, expected, unit: hub.unit })}</strong></p>
      <p className="nx-meta">{mismatchText(cell, hub.unit, t)}</p>
      <p className="nx-meta">{t("ops.mismatch.next", { expected, nominated })}</p>
      {canRecord ? (
        <p className="ops-sheet-actions">
          {actions.map((action) => (
            <Button key={action} size="sm" variant={action === "reinstruct" ? "primary" : "secondary"} disabled={busy} onClick={() => void record(action)}>
              {t(`ops.mismatch.${action}`, { quantity: action === "accept" ? nominated : expected })}
            </Button>
          ))}
        </p>
      ) : null}
      {message ? <p className="nx-meta" role="status">{message}</p> : null}
    </div>
  );
}

/**
 * Record a re-nomination agreed with the agent (review T16): the new quantity, when and with
 * whom. It becomes the line's expected quantity for the day. Recorded by hand, audited; nothing
 * is sent.
 */
export function RenominationForm({ hub, row, data, nowMs, t, onRecorded }: { hub: OperationsHubDTO; row: OperationsRowDTO; data: OperationsTimelineDTO; nowMs: number; t: Translate; onRecorded: () => void }) {
  const days = data.days.filter((day) => day.tracked && row.days[day.gas_day]?.status);
  const zone = hubZone(hub.hub);
  const words = useCountdownWords();
  const [open, setOpen] = useState(false);
  const [gasDay, setGasDay] = useState(days[0]?.gas_day ?? "");
  const [quantity, setQuantity] = useState("");
  const [time, setTime] = useState(() => zonedClock(nowMs, zone, words).slice(0, 5));
  const [who, setWho] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const cell = row.days[gasDay];
  if (!days.length) return null;
  const submit = async () => {
    const value = Number(quantity.replace(/,/g, ""));
    if (!cell || !Number.isFinite(value) || value < 0 || !/^\d{2}:\d{2}$/.test(time)) {
      setMessage(t("ops.drawer.renom.invalid"));
      return;
    }
    // The hub unit back to MWh by the line's own ratio (the unit authority's, never a factor here).
    const ratio = cell.quantity.value ? cell.quantity.mwh / cell.quantity.value : 1;
    setBusy(true);
    setMessage(null);
    try {
      await api.recordGasDayStatus({
        gas_day: gasDay,
        line_ref: cell.ref,
        step: cell.status?.step === "lng_send_out" ? "lng_send_out" : "renomination",
        status: "renominated",
        quantity_mwh: Math.round(Math.abs(value * ratio) * 1000) / 1000,
        note: t("ops.drawer.renom.note", { time, zone: hubZoneOn(hub.hub, gasDay, words), who: who || "–" }),
      });
      setMessage(t("ops.drawer.renom.done"));
      setOpen(false);
      onRecorded();
    } catch (error) {
      setMessage(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="ops-renom" data-ops-renomination="">
      {open ? (
        <form className="ops-renom-form" onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <h3 className="ops-h3">{t("ops.drawer.renominate")}</h3>
          <label>
            <span className="field-label">{t("ops.drawer.renom.day")}</span>
            <select value={gasDay} onChange={(event) => setGasDay(event.target.value)}>
              {days.map((day) => <option key={day.gas_day} value={day.gas_day}>{deskDay(day.gas_day, true)}</option>)}
            </select>
          </label>
          <label>
            <span className="field-label">{t("ops.drawer.renom.quantity", { unit: hub.unit })}</span>
            <input type="text" inputMode="decimal" value={quantity} placeholder={cell ? String(Math.abs(cell.quantity.value)) : ""} onChange={(event) => setQuantity(event.target.value)} />
          </label>
          <label>
            <span className="field-label" data-ops-renom-zone={hubZoneOn(hub.hub, gasDay, words)}>{t("ops.drawer.renom.time", { zone: hubZoneOn(hub.hub, gasDay, words) })}</span>
            <input type="text" inputMode="numeric" pattern="[0-2][0-9]:[0-5][0-9]" placeholder="HH:MM" maxLength={5} value={time} onChange={(event) => setTime(event.target.value)} />
          </label>
          <label>
            <span className="field-label">{t("ops.drawer.renom.who")}</span>
            <input type="text" value={who} maxLength={120} onChange={(event) => setWho(event.target.value)} />
          </label>
          <p className="ops-sheet-actions">
            <Button size="sm" variant="primary" type="submit" loading={busy}>{t("ops.drawer.renom.submit")}</Button>
            <Button size="sm" variant="quiet" onClick={() => setOpen(false)}>{t("ops.review.cancel")}</Button>
          </p>
        </form>
      ) : (
        <p className="ops-sheet-actions"><Button size="sm" variant="secondary" onClick={() => setOpen(true)}>{t("ops.drawer.renominate")}</Button></p>
      )}
      {message ? <p className="nx-meta" role="status">{message}</p> : null}
    </div>
  );
}

/** A quote whose delivery window holds the gas day's start at the hub (05:00 UTC in winter). */
export function priceForDay(quotes: readonly MarketQuoteDTO[], hub: string, gasDay: string): MarketQuoteDTO | null {
  const start = Date.parse(`${gasDay}T05:00:00Z`);
  const candidates = quotes.filter((quote) => quote.hub.toUpperCase() === hub.toUpperCase() && Date.parse(quote.delivery_start_utc) <= start && Date.parse(quote.delivery_end_utc) > start);
  // The shortest window is the day's own product (DA before WE before BOM before the month).
  return candidates.sort((a, b) => (Date.parse(a.delivery_end_utc) - Date.parse(a.delivery_start_utc)) - (Date.parse(b.delivery_end_utc) - Date.parse(b.delivery_start_utc)))[0] ?? null;
}

export function quotePrice(quote: MarketQuoteDTO): number | null {
  if (quote.last_price !== null && quote.last_price !== undefined) return quote.last_price;
  if (quote.bid_price !== null && quote.bid_price !== undefined && quote.ask_price !== null && quote.ask_price !== undefined) return (quote.bid_price + quote.ask_price) / 2;
  return null;
}

export function CargoDetail({ data, hub, row, cargoId, nowMs, t, words }: { data: OperationsTimelineDTO; hub: OperationsHubDTO; row: OperationsRowDTO; cargoId: string; nowMs: number; t: Translate; words: CountdownWords }) {
  // A send-out day's value at its hub's price: the desk's quotes, read here (the drawer is the
  // only part of the screen that needs them, so the screen does not re-render on a tick).
  const quotes = useApiStore((state) => state.marketQuotes);
  const plan = useCachedRead<CargoPlanDTO>(readKey(`/lng/cargoes/${cargoId}/plan`), (signal) => api.cargoPlan(cargoId, undefined, { signal }).then((r) => r.data));
  const pills = useSimulatedPills();
  const tracked = new Set(data.days.filter((day) => day.tracked).map((day) => day.gas_day));
  const sendOut = Object.values(row.days).sort((a, b) => a.gas_day.localeCompare(b.gas_day));
  const contract = plan.data?.contract ?? null;
  const payCurrency = contract ? String((contract as Record<string, unknown>).currency ?? (contract as Record<string, unknown>).payment_currency ?? (contract as Record<string, unknown>).price_currency ?? "") : "";
  const values = sendOut.map((cell) => {
    const quote = priceForDay(quotes, hub.hub, cell.gas_day);
    const price = quote ? quotePrice(quote) : null;
    // Value in the hub's currency per MWh: NBP is quoted in pence per therm, not valued here.
    const value = price !== null && quote && /\/MWh$/i.test(quote.unit) ? price * Math.abs(cell.quantity.mwh) : null;
    return { cell, quote, price, value };
  });
  const valueCurrency = values.find((item) => item.quote)?.quote?.currency ?? hub.currency;
  const anyValue = values.some((item) => item.value !== null);
  // The berth in the terminal's own zone: UK time for a GB terminal (review 13).
  const zone = hubZone([hub.hub, plan.data?.cargo.destination_terminal ?? ""].join(" "));
  return (
    <div className="ops-cargo" data-ops-cargo={cargoId}>
      {plan.loading && !plan.data ? <p className="nx-quiet" role="status">{t("ops.reading_short")}</p> : null}
      {plan.error && !plan.data ? <ErrLine text={t("ops.error.cargo")} t={t} onRetry={plan.refresh} /> : null}
      {plan.data ? (
        <p className="nx-meta">
          {[plan.data.cargo.vessel_name, plan.data.cargo.destination_terminal, plan.data.plan.berth_utc ? t("ops.cargo.berth", { at: clockText(Date.parse(plan.data.plan.berth_utc), nowMs, zone, words) }) : null, t(`ops.cargo.slot.${plan.data.plan.slot_status}`, { defaultValue: plan.data.plan.slot_status })].filter(Boolean).join(" · ")}
        </p>
      ) : null}
      <h3 className="ops-h3">{t("ops.cargo.by_day")}</h3>
      <table className="ops-detail-table" data-ops-cargo-days="">
        <thead>
          <tr>
            <th scope="col">{t("ops.detail.day")}</th>
            <th scope="col" className="ops-num">{t("ops.cargo.send_out", { unit: hub.unit })}</th>
            <th scope="col">{t("ops.detail.status")}</th>
            <th scope="col" className="ops-num">{t("ops.cargo.value", { currency: valueCurrency })}</th>
          </tr>
        </thead>
        <tbody>
          {values.map(({ cell, quote, price, value }) => {
            const word = cellWord(cell, tracked.has(cell.gas_day));
            return (
              <tr key={cell.gas_day}>
                <th scope="row" className="ops-detail-day">{deskDay(cell.gas_day, true)}</th>
                <td className="ops-num">{quantityText(cell.quantity.value, hub.unit, false)}{cell.simulated && pills ? <SimTag t={t} /> : null}</td>
                <td><span className={`ops-tone-${wordTone(word)}`}>{t(`ops.word.${word}`)}</span></td>
                <td className="ops-num" title={quote ? t("ops.cargo.value_title", { product: quote.product, price: formatMeasure("price", price, { bare: true }), unit: quote.unit }) : undefined}>
                  {value === null ? <NoSource /> : (
                    <>
                      {moneyText(value, quote?.currency ?? hub.currency)}
                      {quote?.simulated ? <SimTag t={t} /> : null}
                    </>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <h3 className="ops-h3">{t("ops.cargo.fx_title")}</h3>
      <p data-ops-fx="">
        {!plan.data
          ? t("ops.reading_short")
          : !payCurrency
            ? t("ops.cargo.fx_unknown")
            : payCurrency.toUpperCase() === valueCurrency.toUpperCase()
              ? t("ops.cargo.fx_none", { currency: payCurrency })
              : anyValue
                ? t("ops.cargo.fx_exposure", { pay: payCurrency, currency: valueCurrency })
                : t("ops.cargo.fx_exposure_no_value", { pay: payCurrency, currency: valueCurrency })}
      </p>
      <p className="nx-meta">{t("ops.cargo.fx_reminder")}</p>
      {plan.data?.plan.months.length ? (
        <>
          <h3 className="ops-h3">{t("ops.cargo.exposure")}</h3>
          <table className="ops-detail-table">
            <thead>
              <tr>
                <th scope="col">{t("ops.cargo.month")}</th>
                <th scope="col" className="ops-num">{t("ops.cargo.physical")}</th>
                <th scope="col" className="ops-num">{t("ops.cargo.hedged")}</th>
                <th scope="col" className="ops-num">{t("ops.cargo.open")}</th>
              </tr>
            </thead>
            <tbody>
              {plan.data.plan.months.map((month) => (
                <tr key={`${month.hub}:${month.month}`}>
                  <th scope="row">{month.hub} {formatMonth(month.month)}</th>
                  <td className="ops-num">{quantityText(month.physical_mwh, "MWh", false)}</td>
                  <td className="ops-num">{quantityText(month.hedge_mwh, "MWh", false)}</td>
                  <td className="ops-num">{quantityText(month.net_mwh, "MWh", false)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="nx-meta">{t("ops.cargo.exposure_note")}</p>
        </>
      ) : null}
    </div>
  );
}

export function formatMonth(month: string): string {
  const match = /^(\d{4})-(\d{2})$/.exec(month);
  if (!match) return month;
  const names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${names[Number(match[2]) - 1]}-${match[1].slice(2)}`;
}
