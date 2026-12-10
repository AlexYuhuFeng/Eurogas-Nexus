/**
 * Today, the whole-book plan's steps to take now and what the plan leaves open (WB-2), shared
 * by the plan in force (`WholeBookRow`) and a what-if's answer (`WholeBookWhatIf`). Every
 * figure is the run's own; nothing is worked out here.
 */
import { useState } from "react";

import type { WholeBookHedgeDTO, WholeBookNowDTO, WholeBookNowStepDTO, WholeBookOptionDTO, WholeBookPlanDTO } from "@/api/wholeBook";
import { useInstantFormatter } from "@/app/time/useInstant";
import { bilateralAsk, cashOutKey, daySpan, hedgeKey, leftOut, moneyText, nowStepKey, priceText, quantityText, signedMoney, signedMwh, splitHedges, splitNow, stockText } from "@/app/model/wholeBookModel";
import { BilateralRoom, useMayReadRoom } from "@/components/today/WholeBookBilateral";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** What leaving a step out does to the plan: the run's own costing, never worked out here. */
function LeftOut({ step, currency, t }: { step: WholeBookNowStepDTO; currency: string; t: Translate }) {
  const found = leftOut(step);
  if (found.kind !== "worse") return <span className="recon-meta muted">{t(`wholebook.left_out.${found.kind}`)}</span>;
  return (
    <>
      {found.amount > 0 && signedMoney(-found.amount, currency)}
      {found.shortMwh > 0 && <span className="recon-meta muted"> {t("wholebook.left_out.short", { mwh: Math.round(found.shortMwh).toLocaleString("en-GB") })}</span>}
    </>
  );
}

function NowStep({ step, currency, t, language, nowMs }: { step: WholeBookNowStepDTO; currency: string; t: Translate; language: string; nowMs: number }) {
  const formatInstant = useInstantFormatter();
  // A sell step names no buyer: who it could be dealt with bilaterally is one press away.
  const [roomOpen, setRoomOpen] = useState(false);
  const mayAsk = useMayReadRoom();
  const sale = mayAsk ? bilateralAsk(step) : null;
  // A cut-off that has passed since the plan was made says nothing to act on.
  const by = step.by && Date.parse(step.by.at_utc) > nowMs ? step.by : null;
  const due = by ? formatInstant(by.at_utc, { nowMs }) : null;
  const capped = step.capped_by;
  const limit = capped ? (capped.code === "outage" ? capped.label : t(`wholebook.capped.${capped.code}`)) : null;
  const stands =
    step.scheduled_mwh === null
      ? null
      : step.kind === "send_out"
        ? step.scheduled_mwh > 0
          ? t("wholebook.cargo_plan", { quantity: quantityText(step.scheduled_mwh, step.day, step.last_day) })
          : t("wholebook.cargo_plan_none")
        : step.scheduled_mwh > 0
          ? t("wholebook.scheduled", { quantity: quantityText(step.scheduled_mwh, step.day, step.last_day) })
          : t("wholebook.scheduled_none");
  return (
    <>
      <tr data-step={step.kind} data-status={step.status ?? undefined}>
        <th scope="row" className="recon-cell-name">
          {t(nowStepKey(step))} <span className="recon-meta muted">{step.label}</span>
          {(step.status === "new" || step.status === "changed") && <span className="recon-meta"> {t(`wholebook.now.${step.status}`)}</span>}
          {sale !== null && (
            <>
              {" "}
              <button type="button" className="gasday-link" aria-expanded={roomOpen} onClick={() => setRoomOpen((open) => !open)}>
                {t("wholebook.room.ask")}
              </button>
            </>
          )}
        </th>
        <td>
          {daySpan(step.day, step.last_day, language)}
          {by && due && (
            <span className="recon-meta muted" title={`${due.title} · ${t(`today.gas_day.basis_of.${by.basis}`, { source: by.source })}`}>
              {" "}
              {t("wholebook.by", { time: due.text })}
            </span>
          )}
        </td>
        <td className="recon-num">
          {step.kind === "book_storage" ? t("wholebook.up_to", { quantity: stockText(step.mwh) }) : quantityText(step.mwh, step.day, step.last_day)}
          {stands && <span className="recon-meta muted"> {stands}</span>}
          {limit && <span className="recon-meta muted"> {t("wholebook.capped", { limit })}</span>}
        </td>
        <td className="recon-num">
          {step.price_per_mwh !== null && priceText(step.price_per_mwh)}
          {step.price_basis === "month" && <span className="recon-meta muted"> {t("wholebook.month_price")}</span>}
          {step.kind === "book_storage" && <span className="recon-meta muted"> {t("wholebook.per_day_held")}</span>}
        </td>
        <td className="recon-num">{step.amount !== null && signedMoney(step.amount, currency)}</td>
        <td className="recon-num">
          <LeftOut step={step} currency={currency} t={t} />
        </td>
      </tr>
      {sale !== null && roomOpen && (
        <tr data-whole-book="bilateral">
          <td colSpan={6}>
            <BilateralRoom amount={sale} currency={currency} t={t} />
          </td>
        </tr>
      )}
    </>
  );
}

/** What to do now: the best plan's differences from the book on the gas days that have a schedule, then what it books ahead. */
export function Now({ now, currency, t, language, nowMs }: { now: WholeBookNowDTO; currency: string; t: Translate; language: string; nowMs: number }) {
  const { soon, ahead } = splitNow(now);
  const days = daySpan(now.days[0] ?? "", now.days[now.days.length - 1] ?? "", language);
  const key = (step: WholeBookNowStepDTO) => `${step.kind}|${step.where}|${step.day}`;
  return (
    <div data-whole-book="now">
      {soon.length === 0 && <p className="recon-text">{t("wholebook.now.none", { days })}</p>}
      {(soon.length > 0 || ahead.length > 0) && (
        <div className="recon-scroll">
          <table className="recon-table" data-whole-book="now-steps">
            <caption className="ds-visually-hidden">{t("wholebook.now.caption", { currency })}</caption>
            <thead>
              <tr>
                <th scope="col">{soon.length > 0 ? t("wholebook.now.title", { days }) : t("wholebook.now.ahead")}</th>
                <th scope="col">{t("wholebook.col.day")}</th>
                <th scope="col" className="recon-num">{t("wholebook.col.quantity")}</th>
                <th scope="col" className="recon-num">{t("wholebook.col.price")}</th>
                <th scope="col" className="recon-num">{t("wholebook.col.amount")}</th>
                <th scope="col" className="recon-num">{t("wholebook.col.left_out")}</th>
              </tr>
            </thead>
            <tbody>
              {soon.map((step) => (
                <NowStep key={key(step)} step={step} currency={currency} t={t} language={language} nowMs={nowMs} />
              ))}
            </tbody>
            {soon.length > 0 && ahead.length > 0 && (
              <tbody>
                <tr>
                  <th scope="colgroup" colSpan={6} className="recon-cell-name">
                    {t("wholebook.now.ahead")}
                  </th>
                </tr>
              </tbody>
            )}
            {ahead.length > 0 && (
              <tbody data-whole-book="ahead">
                {ahead.map((step) => (
                  <NowStep key={key(step)} step={step} currency={currency} t={t} language={language} nowMs={nowMs} />
                ))}
              </tbody>
            )}
          </table>
        </div>
      )}
      {now.later > 0 && <p className="recon-note muted">{t("wholebook.now.later", { count: now.later })}</p>}
    </div>
  );
}

/** What the best plan still leaves open: firm gas short and gas with nowhere to go. Always in view. */
export function Exceptions({ plan, best, t, language }: { plan: Pick<WholeBookPlanDTO, "currency">; best: WholeBookOptionDTO; t: Translate; language: string }) {
  const cashed = best.imbalances ?? [];
  if (best.shortfalls.length === 0 && best.unplaced.length === 0 && cashed.length === 0) return null;
  return (
    <ul className="recon-breaks" data-whole-book="exceptions">
      {best.shortfalls.map((item) => (
        <li key={`${item.outflow_id}|${item.first_day}`} className="recon-text" data-whole-book="short">
          {t("wholebook.short", { name: item.label || item.outflow_id, quantity: quantityText(item.mwh_per_day, item.first_day, item.last_day), day: daySpan(item.first_day, item.last_day, language) })}
          <span className="recon-meta muted"> {item.amount === null ? t("wholebook.short_no_penalty") : signedMoney(item.amount, plan.currency)}</span>
        </li>
      ))}
      {best.unplaced.map((item) => (
        <li key={`${item.node}|${item.first_day}`} className="recon-text">
          {t(item.terminal ? "wholebook.no_place" : "wholebook.unplaced", {
            hub: item.terminal ?? item.node,
            quantity: quantityText(item.mwh_per_day, item.first_day, item.last_day),
            day: daySpan(item.first_day, item.last_day, language),
          })}
          {item.terminal && <span className="recon-meta muted"> {t("wholebook.no_place_why")}</span>}
        </li>
      ))}
      {cashed.map((item) => (
        <li key={`${item.node}|${item.side}|${item.first_day}`} className="recon-text" data-whole-book={`cash-out-${item.side}`}>
          {t(cashOutKey(item), { hub: item.node, quantity: quantityText(item.mwh_per_day, item.first_day, item.last_day), day: daySpan(item.first_day, item.last_day, language) })}
          <span className="recon-meta muted">
            {" "}
            {t("wholebook.cash_out_at", { price: priceText(item.price_per_mwh) })} · {signedMoney(item.amount, plan.currency)}
          </span>
        </li>
      ))}
    </ul>
  );
}

/**
 * Paper hedges against the plan, by hub and month: only where a hedge has no gas behind it or
 * gas stays open beyond the hedges. The desk's own decision, so it reads beside the plan.
 */
export function Hedges({ hedges, currency, t, language }: { hedges: readonly WholeBookHedgeDTO[] | undefined; currency: string; t: Translate; language: string }) {
  const { flagged, matched } = splitHedges(hedges);
  if (flagged.length === 0 && matched.length === 0) return null;
  return (
    <div data-whole-book="hedges">
      {flagged.length > 0 && (
        <ul className="recon-breaks">
          {flagged.map((row) => (
            <li key={`${row.hub}|${row.month}`} className="recon-text" data-whole-book={`hedge-${row.state}`}>
              {t(hedgeKey(row), { hub: row.hub, day: daySpan(row.first_day, row.last_day, language), quantity: stockText(row.state === "over" ? row.excess_mwh : Math.abs(row.open_mwh)) })}
              <span className="recon-meta muted">
                {" "}
                {t("wholebook.hedge_parts", { exposure: signedMwh(row.exposure_mwh), hedged: signedMwh(row.hedged_mwh) })}
                {row.state === "open" && row.close && row.close.cost !== null && ` · ${t("wholebook.hedge_cost", { amount: moneyText(row.close.cost, currency) })}`}
              </span>
            </li>
          ))}
        </ul>
      )}
      {matched.length > 0 && (
        <p className="recon-note muted" data-whole-book="hedges-matched">
          {t("wholebook.hedges_matched")} {matched.map((row) => `${row.hub} ${daySpan(row.first_day, row.last_day, language)}`).join("; ")}
        </p>
      )}
    </div>
  );
}
