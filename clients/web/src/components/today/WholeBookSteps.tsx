/**
 * Today, the whole-book plan's steps to take now and what the plan leaves open (WB-2), shared
 * by the plan in force (`WholeBookRow`) and a what-if's answer (`WholeBookWhatIf`). Every
 * figure is the run's own; nothing is worked out here.
 */
import type { WholeBookNowDTO, WholeBookNowStepDTO, WholeBookOptionDTO, WholeBookPlanDTO } from "@/api/wholeBook";
import { daySpan, leftOut, nowStepKey, priceText, quantityText, signedMoney, splitNow, stockText } from "@/app/model/wholeBookModel";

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

function NowStep({ step, currency, t, language }: { step: WholeBookNowStepDTO; currency: string; t: Translate; language: string }) {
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
    <tr data-step={step.kind} data-status={step.status ?? undefined}>
      <th scope="row" className="recon-cell-name">
        {t(nowStepKey(step))} <span className="recon-meta muted">{step.label}</span>
        {(step.status === "new" || step.status === "changed") && <span className="recon-meta"> {t(`wholebook.now.${step.status}`)}</span>}
      </th>
      <td>{daySpan(step.day, step.last_day, language)}</td>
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
  );
}

/** What to do now: the best plan's differences from the book on the gas days that have a schedule, then what it books ahead. */
export function Now({ now, currency, t, language }: { now: WholeBookNowDTO; currency: string; t: Translate; language: string }) {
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
                <NowStep key={key(step)} step={step} currency={currency} t={t} language={language} />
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
                  <NowStep key={key(step)} step={step} currency={currency} t={t} language={language} />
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
  if (best.shortfalls.length === 0 && best.unplaced.length === 0) return null;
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
    </ul>
  );
}
