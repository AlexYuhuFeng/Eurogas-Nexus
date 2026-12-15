/**
 * Gas days, the whole-book plan (WB-2): the best complete plan for the two weeks of gas days
 * ahead as the latest run left it, in a trader's reading order. First the verdict (the best plan
 * against holding the book as it is, how many steps to take now, what it leaves open), then what
 * caps the plan (a chip each, with where it is fixed), the steps to take now as one table, what
 * the plan leaves open and the open position by hub and month. The whole plan (its schedules as
 * tables by gas day), a what-if the desk asks (`WholeBookWhatIf`) and what the run assumed are
 * one step away. Its own read (`GET /api/desk/whole-book`), re-read when an input the run
 * follows changes. Decision support only (AGENTS.md rule 8): nothing here trades, books or
 * nominates, and nothing is recomputed here.
 */
import { useCallback, useEffect, useState } from "react";

import { api } from "@/api/client";
import type { WholeBookOptionDTO, WholeBookPlanDTO, WholeBookReadDTO } from "@/api/wholeBook";
import { useLiveTopics } from "@/app/hooks/useLive";
import {
  daySpan,
  moneyText,
  planNameKey,
  priceBasisKey,
  priceText,
  quantityText,
  sendOutSteps,
  signedMoney,
  splitEndings,
  splitPlans,
  stepKey,
  stockText,
  storageStepKey,
  storageSteps,
  takeStepKey,
  triggerKey,
} from "@/app/model/wholeBookModel";
import { blockers, notInTime, planVerdict, replanFailure, type PlanVerdict } from "@/app/model/wholeBookPresentation";
import { formatGasDay } from "@/app/time/timeFormat";
import { useInstantFormatter } from "@/app/time/useInstant";
import { warningLabel } from "@/app/warningLabel";
import { Assumptions, Blockers, Exceptions, FlowTable, Hedges, Now, ResultBox, SendOutTable, VerdictBlock } from "@/components/operations/WholeBookSteps";
import { WholeBookWhatIf } from "@/components/operations/WholeBookWhatIf";
import { EmptyState, Skeleton } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

export interface WholeBookPanelProps {
  t: Translate;
  language: string;
  nowMs: number;
}

/** The inputs the run follows: a change to any of them may have left a new plan. */
const TOPICS = ["prices", "outages", "cargoes", "book", "capacity", "tariffs"] as const;

/** The verdict sentence: the best plan against holding the book as it is (the held option's own figure). */
function verdictLine(verdict: PlanVerdict, days: string, currency: string, t: Translate): string {
  if (verdict.held === "none" || verdict.heldVsBest === null) return t("wholebook.best", { days });
  return t(`wholebook.verdict.${verdict.held}`, { days, amount: moneyText(verdict.heldVsBest, currency) });
}

/** What follows the verdict: how many steps to take now, and what the plan leaves open, each as the server states it. */
function verdictFacts(verdict: Pick<PlanVerdict, "toDo" | "changed" | "open">, t: Translate): string[] {
  const facts = [
    verdict.toDo > 0
      ? `${t("wholebook.verdict.steps", { count: verdict.toDo })}${verdict.changed > 0 ? ` (${t("wholebook.verdict.changed", { count: verdict.changed })})` : ""}`
      : t("wholebook.verdict.nothing_now"),
  ];
  const { cashOutMwh, shortMwh, unplacedMwh } = verdict.open;
  if (shortMwh > 0) facts.push(t("wholebook.verdict.short", { quantity: stockText(shortMwh) }));
  if (unplacedMwh > 0) facts.push(t("wholebook.verdict.unplaced", { quantity: stockText(unplacedMwh) }));
  if (cashOutMwh > 0) facts.push(t("wholebook.verdict.cash_out", { quantity: stockText(cashOutMwh) }));
  if (shortMwh === 0 && unplacedMwh === 0 && cashOutMwh === 0) facts.push(t("wholebook.verdict.clean"));
  return facts;
}

/** The whole plan's trades, bookings, storage moves and takes (send-out has its own table). */
function Steps({ best, currency, t, language }: { best: WholeBookOptionDTO; currency: string; t: Translate; language: string }) {
  const moves = storageSteps(best.storage ?? []);
  const takes = best.takes ?? [];
  if (best.actions.length === 0 && moves.length === 0 && takes.length === 0) return sendOutSteps(best.send_out).length === 0 ? <p className="wb-text">{t("wholebook.no_step")}</p> : null;
  return (
    <div className="wb-scroll">
      <table className="wb-table" data-whole-book="steps">
        <caption className="ds-visually-hidden">{t("wholebook.caption", { currency })}</caption>
        <thead>
          <tr>
            <th scope="col">{t("wholebook.col.step")}</th>
            <th scope="col">{t("wholebook.col.day")}</th>
            <th scope="col" className="wb-num">{t("wholebook.col.quantity")}</th>
            <th scope="col" className="wb-num wb-p2">{t("wholebook.col.price")}</th>
            <th scope="col" className="wb-num">{t("wholebook.col.amount")}</th>
          </tr>
        </thead>
        <tbody>
          {best.actions.map((step) => (
            <tr key={`${step.kind}|${step.where}|${step.first_day}`} data-step={step.kind}>
              <th scope="row" className="wb-name">
                {t(stepKey(step.kind))} <span className="wb-meta muted">{step.label || step.where}</span>
              </th>
              <td>{daySpan(step.first_day, step.last_day, language)}</td>
              <td className="wb-num">
                {step.kind === "book_storage" ? t("wholebook.up_to", { quantity: stockText(step.mwh_per_day) }) : quantityText(step.mwh_per_day, step.first_day, step.last_day)}
              </td>
              <td className="wb-num wb-p2">
                {priceText(step.price_per_mwh)}
                {priceBasisKey(step.price_basis) && <span className="wb-meta muted">{t(priceBasisKey(step.price_basis)!)}</span>}
                {step.kind === "book_storage" && <span className="wb-meta muted">{t("wholebook.per_day_held")}</span>}
              </td>
              <td className="wb-num">{signedMoney(step.amount, currency)}</td>
            </tr>
          ))}
          {moves.map((move) => (
            <tr key={`${move.kind}|${move.store}|${move.day}`} data-step={move.kind}>
              <th scope="row" className="wb-name">
                {t(storageStepKey(move))} <span className="wb-meta muted">{move.label}</span>
              </th>
              <td>{daySpan(move.day, move.last_day, language)}</td>
              <td className="wb-num">
                {quantityText(move.mwh, move.day, move.last_day)}
                <span className="wb-meta muted">
                  {move.scheduled_mwh > 0 ? t("wholebook.scheduled", { quantity: quantityText(move.scheduled_mwh, move.day, move.last_day) }) : t("wholebook.scheduled_none")}
                </span>
              </td>
              <td className="wb-num wb-p2">{priceText(move.fee_per_mwh)}</td>
              <td className="wb-num">{signedMoney(move.amount, currency)}</td>
            </tr>
          ))}
          {takes.map((take) => (
            <tr key={`take|${take.inflow}|${take.day}`} data-step="take">
              <th scope="row" className="wb-name">
                {t(takeStepKey(take))} <span className="wb-meta muted">{take.label}</span>
              </th>
              <td>{daySpan(take.day, take.last_day, language)}</td>
              <td className="wb-num">
                {quantityText(take.mwh, take.day, take.last_day)}
                <span className="wb-meta muted">{t("wholebook.scheduled", { quantity: quantityText(take.scheduled_mwh, take.day, take.last_day) })}</span>
              </td>
              <td className="wb-num wb-p2">{priceText(take.price_per_mwh)}</td>
              <td className="wb-num">{signedMoney(take.amount, currency)}</td>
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
        <ul className="wb-list">
          {paying.map((item) => (
            <li key={item.contract} className="wb-text" data-whole-book="ending">
              {t("wholebook.ending", { name: item.label, day: formatGasDay(item.first_day, language), amount: money(item.worth), fee: moneyText(item.fee, plan.currency) })}
              <span className="wb-meta muted">
                {" "}
                {t("wholebook.ending_parts", { count: item.notice_days, within: money(item.within_plan), after: money(item.after_plan), last: formatGasDay(item.last_day, language, true) })}
              </span>
            </li>
          ))}
        </ul>
      )}
      {others.length > 0 && (
        <p className="wb-note muted" data-whole-book="endings-no">
          {t("wholebook.endings_no")}{" "}
          {others.map((item) => [`${item.label} ${money(item.worth)}`, short(item.short_mwh)].filter(Boolean).join(", ")).join("; ")}
        </p>
      )}
    </div>
  );
}

/** Other complete plans against the best, as a small table: what each is worth against it and what it leaves open. */
function Options({ others, currency, t }: { others: readonly WholeBookOptionDTO[]; currency: string; t: Translate }) {
  if (others.length === 0) return null;
  const mwh = (value: number | undefined) => ((value ?? 0) > 0.5 ? stockText(value ?? 0) : "–");
  return (
    <div className="wb-section" data-whole-book="options">
      <p className="wb-h">{t("wholebook.options")}</p>
      <div className="wb-scroll">
        <table className="wb-table">
          <caption className="ds-visually-hidden">{t("wholebook.options")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("wholebook.col.plan")}</th>
              <th scope="col" className="wb-num">{t("wholebook.col.vs_best")}</th>
              <th scope="col" className="wb-num wb-p2">{t("wholebook.col.short")}</th>
              <th scope="col" className="wb-num wb-p3">{t("wholebook.col.unplaced")}</th>
              <th scope="col" className="wb-num wb-p2">{t("wholebook.col.cash_out")}</th>
            </tr>
          </thead>
          <tbody>
            {others.map((item) => (
              <tr key={item.key}>
                <th scope="row" className="wb-name">{t(planNameKey(item.key))}</th>
                <td className="wb-num">{signedMoney(item.value_vs_best, currency)}</td>
                <td className="wb-num wb-p2">{mwh(item.short_mwh)}</td>
                {/* Gas a plan leaves with no buyer counts for nothing in it: say how much. */}
                <td className="wb-num wb-p3">{mwh(item.unplaced_mwh)}</td>
                <td className="wb-num wb-p2">{mwh(item.imbalance_mwh)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Every step of the plan over all its gas days, its schedules as tables, and the plans it beat. */
function WholePlan({ plan, best, others, t, language }: { plan: WholeBookPlanDTO; best: WholeBookOptionDTO; others: WholeBookOptionDTO[]; t: Translate; language: string }) {
  return (
    <>
      {!plan.idle && <Steps best={best} currency={plan.currency} t={t} language={language} />}
      {plan.takes_worth && (best.takes ?? []).length > 0 && (
        <p className="wb-text" data-whole-book="takes-worth">
          {t("wholebook.takes_worth", { amount: signedMoney(plan.takes_worth.amount, plan.currency) })}
        </p>
      )}
      <SendOutTable rows={best.send_out} t={t} language={language} />
      <FlowTable flows={best.flows} t={t} language={language} />
      <Endings plan={plan} t={t} language={language} />
      <Options others={others} currency={plan.currency} t={t} />
    </>
  );
}

export function WholeBookPanel({ t, language, nowMs }: WholeBookPanelProps) {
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
  const planned = plan && at ? `${t("wholebook.meta", { time: at.text, trigger: t(triggerKey(plan.trigger.event_type)) })}${plan.simulated ? ` · ${t("wholebook.simulated")}` : ""}` : null;
  const days = plan ? daySpan(plan.days[0] ?? "", plan.days[plan.days.length - 1] ?? "", language) : "";
  const verdict = plan && best ? planVerdict(plan, best, nowMs) : null;
  // Re-planning failed since the plan shown: said first, so the plan reads as the last good one.
  const stale = replanFailure(plan ?? data?.empty ?? {});
  const staleLine = stale
    ? t(plan ? "wholebook.stale" : "wholebook.empty.failed", {
        planned: stale.plannedAt ? formatInstant(stale.plannedAt, { nowMs })?.text ?? stale.plannedAt : "",
        failed: formatInstant(stale.failedAt, { nowMs })?.text ?? stale.failedAt,
        reason: stale.reason,
      })
    : null;
  // What the re-plan's time budget left unworked: said as such, never read as nothing.
  const late = plan ? notInTime(plan) : null;
  const lateLine = late
    ? t("wholebook.not_in_time", {
        what: [
          ...(late.steps > 0 ? [t("wholebook.not_in_time.steps", { count: late.steps })] : []),
          ...(late.endings.length > 0 ? [t("wholebook.not_in_time.endings", { names: late.endings.join(", ") })] : []),
          ...(late.takesWorth ? [t("wholebook.not_in_time.takes_worth")] : []),
        ].join("; "),
      })
    : null;
  return (
    <section className="nx-pnl ops-plan" aria-labelledby="ops-plan-title" data-ops-panel="plan">
      <header className="nx-ph">
        <h2 id="ops-plan-title">{t("wholebook.title")}</h2>
        <span className="nx-meta">{planned ?? t("wholebook.purpose")}</span>
      </header>
      <div className="nx-pb wb-body">
        {failed && <p className="wb-error" role="alert">{t("wholebook.failed")}</p>}
        {!data && !failed ? (
          <Skeleton label={t("wholebook.loading")} rows={3} />
        ) : !plan || !best || !verdict ? (
          data ? <EmptyState compact reason={t(`wholebook.empty.${data.empty?.code ?? "no_plan"}`)} next={data.empty?.code === "not_in_scope" ? undefined : staleLine ?? t("wholebook.empty.no_plan_next")} /> : null
        ) : (
          <ResultBox hook="plan">
            {staleLine && <p className="wb-error" role="status" data-whole-book="stale">{staleLine}</p>}
            {lateLine && <p className="wb-meta muted" data-whole-book="not-in-time">{lateLine}</p>}
            <VerdictBlock
              tone={verdict.tone}
              badge={t(planNameKey(best.key))}
              line={plan.idle ? t("wholebook.idle") : verdictLine(verdict, days, plan.currency, t)}
              facts={plan.idle ? [] : verdictFacts(verdict, t)}
              meta={
                plan.now && !plan.idle
                  ? others.length > 0
                    ? t("wholebook.proof_next", { name: t(planNameKey(others[0].key)), amount: moneyText(others[0].value_vs_best, plan.currency) })
                    : t("wholebook.proof_only")
                  : ""
              }
              metaHook="proof"
            />
            <Blockers items={blockers({ steps: plan.now?.steps ?? [], restrictions: plan.restrictions, notPriced: plan.not_priced }, nowMs)} currency={plan.currency} t={t} />
            {plan.now && !plan.idle && <Now now={plan.now} currency={plan.currency} t={t} language={language} nowMs={nowMs} />}
            <Exceptions best={best} currency={plan.currency} t={t} language={language} />
            <Hedges hedges={plan.hedges} currency={plan.currency} t={t} language={language} />
            {plan.now ? (
              <details className="wb-group" data-whole-book="whole-plan">
                <summary className="wb-text">{t("wholebook.whole_plan", { days })}</summary>
                <WholePlan plan={plan} best={best} others={others} t={t} language={language} />
              </details>
            ) : (
              <WholePlan plan={plan} best={best} others={others} t={t} language={language} />
            )}
            <WholeBookWhatIf t={t} language={language} nowMs={nowMs} />
            <Assumptions
              t={t}
              notes={[
                ...(planned ? [planned] : []),
                ...(plan.not_priced > 0 ? [t("wholebook.not_priced", { count: plan.not_priced, currency: plan.currency })] : []),
                ...plan.warnings.map((code) => warningLabel(code, t)),
              ]}
              lines={[...plan.assumptions, ...plan.left_out]}
            />
          </ResultBox>
        )}
        <p className="wb-note muted">{t("wholebook.read_only")}</p>
      </div>
    </section>
  );
}
