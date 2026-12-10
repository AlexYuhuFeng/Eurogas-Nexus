/**
 * Today, the whole-book plan (WB-2): the best complete plan for the two weeks of gas days
 * ahead as the latest run left it. What shows first is what to do now: the steps that differ
 * from what the book holds or has scheduled, each with what leaving it out would cost. The
 * whole plan, what each outage costs the book, what ending a contract early would be worth
 * and the other complete options are one step away. Its own read
 * (`GET /api/desk/whole-book`), re-read when an input the run follows changes. Decision
 * support only (AGENTS.md rule 8): nothing here trades, books or nominates, and nothing is
 * recomputed here.
 */
import { useCallback, useEffect, useState } from "react";

import { api } from "@/api/client";
import type { WholeBookNowDTO, WholeBookNowStepDTO, WholeBookOptionDTO, WholeBookPlanDTO, WholeBookReadDTO } from "@/api/wholeBook";
import { useLiveTopics } from "@/app/hooks/useLive";
import {
  daySpan,
  flowsByRoute,
  leftOut,
  moneyText,
  nowStepKey,
  planNameKey,
  planTone,
  priceText,
  quantityText,
  sendOutStepKey,
  sendOutSteps,
  signedMoney,
  splitEndings,
  splitNow,
  splitPlans,
  stepKey,
  stockText,
  storageStepKey,
  storageSteps,
  takeStepKey,
  triggerKey,
} from "@/app/model/wholeBookModel";
import { formatGasDay } from "@/app/time/timeFormat";
import { useInstantFormatter } from "@/app/time/useInstant";
import { warningLabel } from "@/app/warningLabel";
import { EmptyState, Skeleton, StatusBadge } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface WholeBookRowProps {
  t: Translate;
  language: string;
  nowMs: number;
}

/** The inputs the run follows: a change to any of them may have left a new plan. */
const TOPICS = ["prices", "outages", "cargoes", "book", "capacity", "tariffs"] as const;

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
function Now({ now, currency, t, language }: { now: WholeBookNowDTO; currency: string; t: Translate; language: string }) {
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

function Steps({ best, currency, t, language }: { best: WholeBookOptionDTO; currency: string; t: Translate; language: string }) {
  const moves = storageSteps(best.storage ?? []);
  const takes = best.takes ?? [];
  const sent = sendOutSteps(best.send_out);
  if (best.actions.length === 0 && moves.length === 0 && takes.length === 0 && sent.length === 0) return <p className="recon-text">{t("wholebook.no_step")}</p>;
  return (
    <div className="recon-scroll">
      <table className="recon-table" data-whole-book="steps">
        <caption className="ds-visually-hidden">{t("wholebook.caption", { currency })}</caption>
        <thead>
          <tr>
            <th scope="col">{t("wholebook.col.step")}</th>
            <th scope="col">{t("wholebook.col.day")}</th>
            <th scope="col" className="recon-num">{t("wholebook.col.quantity")}</th>
            <th scope="col" className="recon-num">{t("wholebook.col.price")}</th>
            <th scope="col" className="recon-num">{t("wholebook.col.amount")}</th>
          </tr>
        </thead>
        <tbody>
          {best.actions.map((step) => (
            <tr key={`${step.kind}|${step.where}|${step.first_day}`} data-step={step.kind}>
              <th scope="row" className="recon-cell-name">
                {t(stepKey(step.kind))} <span className="recon-meta muted">{step.label || step.where}</span>
              </th>
              <td>{daySpan(step.first_day, step.last_day, language)}</td>
              <td className="recon-num">
                {step.kind === "book_storage" ? t("wholebook.up_to", { quantity: stockText(step.mwh_per_day) }) : quantityText(step.mwh_per_day, step.first_day, step.last_day)}
              </td>
              <td className="recon-num">
                {priceText(step.price_per_mwh)}
                {step.price_basis === "month" && <span className="recon-meta muted"> {t("wholebook.month_price")}</span>}
                {step.kind === "book_storage" && <span className="recon-meta muted"> {t("wholebook.per_day_held")}</span>}
              </td>
              <td className="recon-num">{signedMoney(step.amount, currency)}</td>
            </tr>
          ))}
          {moves.map((move) => (
            <tr key={`${move.kind}|${move.store}|${move.day}`} data-step={move.kind}>
              <th scope="row" className="recon-cell-name">
                {t(storageStepKey(move))} <span className="recon-meta muted">{move.label}</span>
              </th>
              <td>{daySpan(move.day, move.last_day, language)}</td>
              <td className="recon-num">
                {quantityText(move.mwh, move.day, move.last_day)}{" "}
                <span className="recon-meta muted">
                  {move.scheduled_mwh > 0 ? t("wholebook.scheduled", { quantity: quantityText(move.scheduled_mwh, move.day, move.last_day) }) : t("wholebook.scheduled_none")}
                </span>
              </td>
              <td className="recon-num">{priceText(move.fee_per_mwh)}</td>
              <td className="recon-num">{signedMoney(move.amount, currency)}</td>
            </tr>
          ))}
          {sent.map((row) => (
            <tr key={`send|${row.terminal}|${row.day}`} data-step="send_out">
              <th scope="row" className="recon-cell-name">
                {t(sendOutStepKey(row))} <span className="recon-meta muted">{row.label}</span>
              </th>
              <td>{daySpan(row.day, row.last_day, language)}</td>
              <td className="recon-num">
                {quantityText(row.mwh, row.day, row.last_day)}{" "}
                <span className="recon-meta muted">
                  {row.scheduled_mwh > 0 ? t("wholebook.cargo_plan", { quantity: quantityText(row.scheduled_mwh, row.day, row.last_day) }) : t("wholebook.cargo_plan_none")}
                </span>
              </td>
              <td className="recon-num" />
              <td className="recon-num" />
            </tr>
          ))}
          {takes.map((take) => (
            <tr key={`take|${take.inflow}|${take.day}`} data-step="take">
              <th scope="row" className="recon-cell-name">
                {t(takeStepKey(take))} <span className="recon-meta muted">{take.label}</span>
              </th>
              <td>{daySpan(take.day, take.last_day, language)}</td>
              <td className="recon-num">
                {quantityText(take.mwh, take.day, take.last_day)}{" "}
                <span className="recon-meta muted">{t("wholebook.scheduled", { quantity: quantityText(take.scheduled_mwh, take.day, take.last_day) })}</span>
              </td>
              <td className="recon-num">{priceText(take.price_per_mwh)}</td>
              <td className="recon-num">{signedMoney(take.amount, currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** What ending a contract early would be worth: beside the plan, never one of its steps. */
function Endings({ plan, t, language }: { plan: WholeBookPlanDTO; t: Translate; language: string }) {
  const { paying, others } = splitEndings(plan.endings);
  if (paying.length === 0 && others.length === 0) return null;
  const money = (amount: number) => signedMoney(amount, plan.currency);
  const short = (mwh: number) => (mwh > 0.5 ? t("wholebook.option_short", { mwh: Math.round(mwh).toLocaleString("en-GB") }) : null);
  return (
    <div data-whole-book="endings">
      {paying.length > 0 && (
        <ul className="recon-breaks">
          {paying.map((item) => (
            <li key={item.contract} className="recon-text" data-whole-book="ending">
              {t("wholebook.ending", { name: item.label, day: formatGasDay(item.first_day, language), amount: money(item.worth), fee: moneyText(item.fee, plan.currency) })}
              <span className="recon-meta muted">
                {" "}
                {t("wholebook.ending_parts", { count: item.notice_days, within: money(item.within_plan), after: money(item.after_plan), last: formatGasDay(item.last_day, language, true) })}
              </span>
            </li>
          ))}
        </ul>
      )}
      {others.length > 0 && (
        <p className="recon-note muted" data-whole-book="endings-no">
          {t("wholebook.endings_no")}{" "}
          {others.map((item) => [`${item.label} ${money(item.worth)}`, short(item.short_mwh)].filter(Boolean).join(", ")).join("; ")}
        </p>
      )}
    </div>
  );
}

/** What the best plan still leaves open: firm gas short and gas with nowhere to go. Always in view. */
function Exceptions({ plan, best, t, language }: { plan: WholeBookPlanDTO; best: WholeBookOptionDTO; t: Translate; language: string }) {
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

function Consequences({ plan, best, t, language }: { plan: WholeBookPlanDTO; best: WholeBookOptionDTO; t: Translate; language: string }) {
  return (
    <ul className="recon-breaks" data-whole-book="consequences">
      {plan.takes_worth && (best.takes ?? []).length > 0 && (
        <li className="recon-text" data-whole-book="takes-worth">
          {t("wholebook.takes_worth", { amount: signedMoney(plan.takes_worth.amount, plan.currency) })}
        </li>
      )}
      {flowsByRoute(best.flows).map((flow) => (
        <li key={flow.route} className="recon-text">
          {t("wholebook.flow", {
            route: flow.label,
            flows: flow.days.map((item) => t("wholebook.flow_day", { quantity: quantityText(item.mwh, item.day, item.lastDay), day: daySpan(item.day, item.lastDay, language) })).join("; "),
          })}
          {!flow.flowChargeHeld && <span className="recon-meta muted"> {t("wholebook.flow_no_charge")}</span>}
        </li>
      ))}
      {plan.restrictions.map((item) => (
        <li key={item.restriction_id} className="recon-text" data-whole-book="restriction">
          {item.costed && item.cost !== null
            ? t("wholebook.outage_cost", { asset: item.label, amount: signedMoney(-item.cost, plan.currency) })
            : t("wholebook.outage_not_costed", { asset: item.label })}
          {item.short_mwh > 0.5 && ` ${t("wholebook.outage_short", { mwh: Math.round(item.short_mwh).toLocaleString("en-GB") })}`}
          {item.message_id && <span className="recon-meta muted"> {[item.source, item.message_id].filter(Boolean).join(" ")}</span>}
        </li>
      ))}
    </ul>
  );
}

/** Every step of the plan over all its gas days, what follows from it and the plans it beat. */
function WholePlan({ plan, best, others, t, language }: { plan: WholeBookPlanDTO; best: WholeBookOptionDTO; others: WholeBookOptionDTO[]; t: Translate; language: string }) {
  return (
    <>
      {!plan.idle && <Steps best={best} currency={plan.currency} t={t} language={language} />}
      <Consequences plan={plan} best={best} t={t} language={language} />
      <Endings plan={plan} t={t} language={language} />
      {others.length > 0 && (
        <p className="recon-note muted" data-whole-book="options">
          {t("wholebook.options")}{" "}
          {others
            .map((item) =>
              [
                t("wholebook.option", { name: t(planNameKey(item.key)), amount: signedMoney(item.value_vs_best, plan.currency) }),
                item.short_mwh > 0.5 ? t("wholebook.option_short", { mwh: Math.round(item.short_mwh).toLocaleString("en-GB") }) : null,
                // Gas a plan leaves with no buyer counts for nothing in it: say how much.
                item.unplaced_mwh > 0.5 ? t("wholebook.option_unplaced", { mwh: Math.round(item.unplaced_mwh).toLocaleString("en-GB") }) : null,
              ]
                .filter(Boolean)
                .join(", "),
            )
            .join("; ")}
        </p>
      )}
    </>
  );
}

export function WholeBookRow({ t, language, nowMs }: WholeBookRowProps) {
  const formatInstant = useInstantFormatter();
  const [data, setData] = useState<WholeBookReadDTO | null>(null);
  const [failed, setFailed] = useState(false);
  const load = useCallback(() => {
    api
      .wholeBookPlan()
      .then((response) => {
        setData(response.data);
        setFailed(false);
      })
      .catch(() => setFailed(true));
  }, []);
  useEffect(load, [load]);
  // The run follows these inputs and keeps a new plan a moment after one changes.
  useLiveTopics(TOPICS, load, { minIntervalMs: 5_000, fallbackMs: 60_000 });

  const plan = data?.plan ?? null;
  const { best, others } = plan ? splitPlans(plan) : { best: null, others: [] };
  const at = plan?.planned_at_utc ? formatInstant(plan.planned_at_utc, { nowMs }) : null;
  return (
    <section className="today-row today-row-whole-book" aria-labelledby="today-row-whole-book" data-today-row="whole_book">
      <header className="today-row-head">
        <h2 id="today-row-whole-book">{t("today.row.whole_book")}</h2>
        <span className="today-row-meta">
          {plan && at
            ? `${t("wholebook.meta", { time: at.text, trigger: t(triggerKey(plan.trigger.event_type)) })}${plan.simulated ? ` · ${t("wholebook.simulated")}` : ""}`
            : t("wholebook.purpose")}
        </span>
      </header>
      {failed && <p className="recon-error" role="alert">{t("wholebook.failed")}</p>}
      {!data && !failed ? (
        <Skeleton label={t("wholebook.loading")} rows={3} />
      ) : !plan || !best ? (
        data ? <EmptyState compact reason={t(`wholebook.empty.${data.empty?.code ?? "no_plan"}`)} next={data.empty?.code === "not_in_scope" ? undefined : t("wholebook.empty.no_plan_next")} /> : null
      ) : (
        <>
          <p className="recon-text">
            <StatusBadge tone={planTone(plan)}>{t(planNameKey(best.key))}</StatusBadge>{" "}
            {plan.idle ? t("wholebook.idle") : t("wholebook.best", { days: daySpan(plan.days[0] ?? "", plan.days[plan.days.length - 1] ?? "", language) })}
          </p>
          {plan.now && !plan.idle && <Now now={plan.now} currency={plan.currency} t={t} language={language} />}
          {plan.now && !plan.idle && (
            <p className="recon-note muted" data-whole-book="proof">
              {others.length > 0
                ? t("wholebook.proof_next", { name: t(planNameKey(others[0].key)), amount: moneyText(others[0].value_vs_best, plan.currency) })
                : t("wholebook.proof_only")}
            </p>
          )}
          <Exceptions plan={plan} best={best} t={t} language={language} />
          {plan.now ? (
            <details data-whole-book="whole-plan">
              <summary className="recon-text">{t("wholebook.whole_plan", { days: daySpan(plan.days[0] ?? "", plan.days[plan.days.length - 1] ?? "", language) })}</summary>
              <WholePlan plan={plan} best={best} others={others} t={t} language={language} />
            </details>
          ) : (
            <WholePlan plan={plan} best={best} others={others} t={t} language={language} />
          )}
          <details className="recon-note muted" data-whole-book="notes">
            <summary>{t("wholebook.notes")}</summary>
            {plan.not_priced > 0 && <p>{t("wholebook.not_priced", { count: plan.not_priced, currency: plan.currency })}</p>}
            {plan.warnings.map((code) => (
              <p key={code}>{warningLabel(code, t)}</p>
            ))}
            <ul>
              {[...plan.assumptions, ...plan.left_out].map((text) => (
                <li key={text}>{text}</li>
              ))}
            </ul>
          </details>
        </>
      )}
      <p className="recon-note muted">{t("wholebook.read_only")}</p>
    </section>
  );
}
