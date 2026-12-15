/**
 * Gas days, the pieces of a whole-book plan as a trader reads it (WB-2), shared by the plan in
 * force (`WholeBookPanel`) and a what-if's answer (`WholeBookWhatIf`, also shown in the search
 * dialog's cargo answer): the verdict, what caps the plan, the steps to take now as one table,
 * what the plan leaves open, the open position, and the schedules as tables by gas day. Every
 * figure is the server's own; nothing is worked out here (`wholeBookPresentation` only sorts
 * and groups). Each piece fits whatever box holds it: the result is a container
 * (`.wb-result`) whose tables drop their least needed columns as it narrows (whole-book.css).
 */
import { useState, type MouseEvent, type ReactNode } from "react";

import type {
  WholeBookAppliedChangeDTO,
  WholeBookFlowDTO,
  WholeBookHedgeDTO,
  WholeBookImbalanceDTO,
  WholeBookNowDTO,
  WholeBookNowStepDTO,
  WholeBookOptionDTO,
  WholeBookSendOutDTO,
} from "@/api/wholeBook";
import { useInstantFormatter } from "@/app/time/useInstant";
import { bilateralAsk, daySpan, leftOut, moneyText, nowStepKey, priceBasisKey, priceText, quantityText, signedMoney, signedMwh, stockText } from "@/app/model/wholeBookModel";
import {
  cargoDays,
  cashOutRanges,
  positionRows,
  splitActions,
  splitChanged,
  type Blocker,
  type FixAt,
} from "@/app/model/wholeBookPresentation";
import { BilateralRoom, useMayReadRoom } from "@/components/operations/WholeBookBilateral";
import { StatusBadge } from "@/components/ui";
import { workspaceTaskSearch } from "@/workspaceNavigation";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** The columns of the action table: eight at full width; `wb-p2`/`wb-p3` go first as the box narrows. */
const ACTION_COLUMNS = 8;

/** The result's box: every piece below sits in it, so it never pushes its panel or dialog wider. */
export function ResultBox({ children, hook, live = false }: { children: ReactNode; hook: string; live?: boolean }) {
  return (
    <div className="wb-result" data-whole-book={hook} aria-live={live ? "polite" : undefined}>
      {children}
    </div>
  );
}

/** A section's quiet heading. */
function Head({ children }: { children: ReactNode }) {
  return <p className="wb-h">{children}</p>;
}

// ---------------------------------------------------------------- verdict

/** The first lines: a badge, the verdict sentence, what it leaves open, and when it was planned (with the simulated mark). */
export function VerdictBlock({ tone, badge, line, facts, meta, metaHook = "verdict-meta" }: { tone: "ok" | "watch" | "info"; badge: string; line: string; facts: readonly string[]; meta: string; metaHook?: string }) {
  return (
    <div className="wb-verdict" data-whole-book="verdict">
      <p className="wb-verdict-line">
        <StatusBadge tone={tone}>{badge}</StatusBadge> {line}
      </p>
      {facts.length > 0 && <p className="wb-text" data-whole-book="verdict-facts">{facts.join(" · ")}</p>}
      {meta && <p className="wb-note muted" data-whole-book={metaHook}>{meta}</p>}
    </div>
  );
}

// ---------------------------------------------------------------- blockers

function follow(event: MouseEvent<HTMLAnchorElement>, search: string) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  const url = new URL(window.location.href);
  url.search = search;
  window.history.pushState({ workspace: url.searchParams.get("workspace") }, "", url);
  window.dispatchEvent(new PopStateEvent("popstate", { state: window.history.state }));
}

function FixLink({ fix, t }: { fix: FixAt; t: Translate }) {
  const search = workspaceTaskSearch(typeof window === "undefined" ? "" : window.location.search, fix.page, fix.task);
  return (
    <a className="wb-link" href={`?${search.replace(/^\?/, "")}`} onClick={(event) => follow(event, search)} data-fix={`${fix.page}/${fix.task}`}>
      {t(fix.labelKey)}
    </a>
  );
}

function blockerName(item: Blocker, currency: string, t: Translate): string {
  switch (item.code) {
    case "cut_off_passed":
      return t("wholebook.blocker.cut_off_passed", { count: item.count });
    case "not_priced":
      return t("wholebook.blocker.not_priced", { count: item.count, currency });
    case "restriction":
    case "outage":
      return item.label ?? t("wholebook.blocker.outage");
    default:
      return t(`wholebook.capped.${item.code}`);
  }
}

function blockerFigure(item: Blocker, currency: string, t: Translate): string | null {
  if (item.code === "restriction") {
    const parts = [item.cost === null ? t("wholebook.blocker.not_costed") : signedMoney(-item.cost, currency)];
    if (item.shortMwh > 0) parts.push(t("wholebook.blocker.short", { quantity: stockText(item.shortMwh) }));
    return parts.join(", ");
  }
  if (item.code === "cut_off_passed" || item.code === "not_priced") return null;
  return item.mwh !== null ? t("wholebook.blocker.limit", { quantity: stockText(item.mwh) }) : t("wholebook.blocker.steps", { count: item.count });
}

/** What caps the plan, each a chip with its figure and where it is fixed; nothing when nothing does. */
export function Blockers({ items, currency, t }: { items: readonly Blocker[]; currency: string; t: Translate }) {
  if (items.length === 0) return null;
  return (
    <div className="wb-blockers" data-whole-book="blockers">
      <Head>{t("wholebook.blockers.title")}</Head>
      <ul className="wb-chips">
        {items.map((item) => {
          const figure = blockerFigure(item, currency, t);
          return (
            <li key={item.key} className="wb-chip" data-blocker={item.code} title={item.source ?? undefined}>
              <span>{blockerName(item, currency, t)}</span>
              {figure && <span className="wb-chip-figure">{figure}</span>}
              {item.fix && <FixLink fix={item.fix} t={t} />}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

// ---------------------------------------------------------------- actions

/** What leaving a step out does to the plan: the run's own costing, never worked out here. */
function LeftOut({ step, currency, t }: { step: WholeBookNowStepDTO; currency: string; t: Translate }) {
  const found = leftOut(step);
  if (found.kind !== "worse") return <span className="wb-meta muted">{t(`wholebook.left_out.${found.kind}`)}</span>;
  return (
    <>
      {found.amount > 0 && signedMoney(-found.amount, currency)}
      {found.shortMwh > 0 && <span className="wb-meta muted"> {t("wholebook.left_out.short", { mwh: Math.round(found.shortMwh).toLocaleString("en-GB") })}</span>}
    </>
  );
}

function ActionRow({ step, currency, t, language, nowMs }: { step: WholeBookNowStepDTO; currency: string; t: Translate; language: string; nowMs: number }) {
  const formatInstant = useInstantFormatter();
  // A sell step names no buyer: who it could be dealt with bilaterally is one press away.
  const [roomOpen, setRoomOpen] = useState(false);
  const mayAsk = useMayReadRoom();
  const sale = mayAsk ? bilateralAsk(step) : null;
  const passed = step.by ? Date.parse(step.by.at_utc) <= nowMs : false;
  const due = step.by ? formatInstant(step.by.at_utc, { nowMs }) : null;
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
  const priceCell = (
    <>
      {step.price_per_mwh !== null && priceText(step.price_per_mwh)}
      {priceBasisKey(step.price_basis) && <span className="wb-meta muted"> {t(priceBasisKey(step.price_basis)!)}</span>}
      {step.kind === "book_storage" && <span className="wb-meta muted"> {t("wholebook.per_day_held")}</span>}
    </>
  );
  const deadline = due ? (
    <span title={`${due.title} · ${t(`wholebook.deadline_basis.${step.by!.basis}`, { source: step.by!.source })}`} data-passed={passed ? "true" : undefined}>
      {passed ? t("wholebook.cut_off_passed", { time: due.text }) : t("wholebook.by", { time: due.text })}
    </span>
  ) : null;
  const limitText = limit ? t("wholebook.capped", { limit }) : null;
  return (
    <>
      <tr data-step={step.kind} data-status={step.status ?? undefined}>
        <th scope="row" className="wb-name">
          {t(nowStepKey(step))} <span className="wb-meta muted">{step.label}</span>
          {(step.status === "new" || step.status === "changed") && <span className="wb-tag" data-status={step.status}>{t(`wholebook.now.${step.status}`)}</span>}
          {sale !== null && (
            <button type="button" className="wb-link wb-room" aria-expanded={roomOpen} onClick={() => setRoomOpen((open) => !open)}>
              {t("wholebook.room.ask")}
            </button>
          )}
          {/* What the dropped columns held, said under the step when the box is too narrow for them. */}
          {(step.price_per_mwh !== null || deadline) && (
            <span className="wb-alt wb-alt-p2 wb-meta muted">
              {step.price_per_mwh !== null && `${t("wholebook.col.price")} ${priceText(step.price_per_mwh)}`}
              {step.price_per_mwh !== null && deadline && " · "}
              {deadline}
            </span>
          )}
          <span className="wb-alt wb-alt-p3 wb-meta muted">
            {t("wholebook.col.left_out")}: <LeftOut step={step} currency={currency} t={t} />
            {limitText && ` · ${limitText}`}
          </span>
        </th>
        <td>{daySpan(step.day, step.last_day, language)}</td>
        <td className="wb-num">
          {step.kind === "book_storage" ? t("wholebook.up_to", { quantity: stockText(step.mwh) }) : quantityText(step.mwh, step.day, step.last_day)}
          {stands && <span className="wb-meta muted">{stands}</span>}
        </td>
        <td className="wb-num wb-p2">{priceCell}</td>
        <td className="wb-num">{step.amount !== null && signedMoney(step.amount, currency)}</td>
        <td className="wb-p2 wb-due">{deadline}</td>
        <td className="wb-num wb-p3">
          <LeftOut step={step} currency={currency} t={t} />
        </td>
        <td className="wb-p3 wb-limit">{limit && <span className="wb-meta">{limit}</span>}</td>
      </tr>
      {sale !== null && roomOpen && (
        <tr data-whole-book="bilateral">
          <td colSpan={ACTION_COLUMNS}>
            <BilateralRoom amount={sale} currency={currency} t={t} />
          </td>
        </tr>
      )}
    </>
  );
}

/** One table of steps: what to do, gas day, quantity, price, amount, cut-off, if left out, limit. */
function ActionTable({ steps, head, caption, hook, currency, t, language, nowMs }: { steps: readonly WholeBookNowStepDTO[]; head: string; caption: string; hook: string; currency: string; t: Translate; language: string; nowMs: number }) {
  const key = (step: WholeBookNowStepDTO) => `${step.kind}|${step.where}|${step.day}`;
  return (
    <div className="wb-scroll">
      <table className="wb-table wb-actions" data-whole-book={hook}>
        <caption className="ds-visually-hidden">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">{head}</th>
            <th scope="col">{t("wholebook.col.day")}</th>
            <th scope="col" className="wb-num">{t("wholebook.col.quantity")}</th>
            <th scope="col" className="wb-num wb-p2">{t("wholebook.col.price")}</th>
            <th scope="col" className="wb-num">{t("wholebook.col.amount")}</th>
            <th scope="col" className="wb-p2">{t("wholebook.col.deadline")}</th>
            <th scope="col" className="wb-num wb-p3">{t("wholebook.col.left_out")}</th>
            <th scope="col" className="wb-p3">{t("wholebook.col.limit")}</th>
          </tr>
        </thead>
        <tbody>
          {steps.map((step) => (
            <ActionRow key={key(step)} step={step} currency={currency} t={t} language={language} nowMs={nowMs} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A collapsed group of steps: its count in the summary, the table on demand. */
function StepGroup({ summary, hook, steps, head, currency, t, language, nowMs }: { summary: string; hook: string; steps: readonly WholeBookNowStepDTO[]; head: string; currency: string; t: Translate; language: string; nowMs: number }) {
  if (steps.length === 0) return null;
  return (
    <details className="wb-group" data-whole-book={`${hook}-group`}>
      <summary className="wb-text">{summary}</summary>
      <ActionTable steps={steps} head={head} caption={summary} hook={hook} currency={currency} t={t} language={language} nowMs={nowMs} />
    </details>
  );
}

/**
 * What to do now: the steps for the gas days that have a schedule whose cut-off is still ahead,
 * soonest first. Steps whose cut-off has passed, bookings for later gas days and the count of
 * later steps are each one line, opened on demand.
 */
export function Now({ now, currency, t, language, nowMs }: { now: WholeBookNowDTO; currency: string; t: Translate; language: string; nowMs: number }) {
  const split = splitActions(now.steps, nowMs);
  const days = daySpan(now.days[0] ?? "", now.days[now.days.length - 1] ?? "", language);
  const common = { currency, t, language, nowMs };
  return (
    <div className="wb-section" data-whole-book="now">
      <Head>{t("wholebook.now.title", { days })}</Head>
      {split.now.length === 0 ? (
        <p className="wb-text">{t("wholebook.now.none", { days })}</p>
      ) : (
        <ActionTable steps={split.now} head={t("wholebook.col.action")} caption={t("wholebook.now.caption", { currency })} hook="now-steps" {...common} />
      )}
      <StepGroup summary={t("wholebook.actions.passed", { count: split.passed.length })} hook="passed" steps={split.passed} head={t("wholebook.col.action")} {...common} />
      <StepGroup summary={t("wholebook.actions.ahead", { count: split.ahead.length })} hook="ahead" steps={split.ahead} head={t("wholebook.now.ahead")} {...common} />
      {now.later > 0 && <p className="wb-note muted">{t("wholebook.now.later", { count: now.later })}</p>}
    </div>
  );
}

/**
 * A what-if's steps: those it adds or changes against the plan before come first; the steps
 * that stay as they are and those that are no longer steps are one line each, opened on demand.
 */
export function ChangedSteps({ now, gone, currency, t, language, nowMs }: { now: WholeBookNowDTO; gone: readonly WholeBookNowStepDTO[]; currency: string; t: Translate; language: string; nowMs: number }) {
  const { changed, stand } = splitChanged(now.steps);
  const common = { currency, t, language, nowMs };
  return (
    <div className="wb-section" data-whole-book="now">
      <Head>{t("wholebook.whatif.changed_title")}</Head>
      {changed.length === 0 ? (
        <p className="wb-text" data-whole-book="what-if-stand">{t("wholebook.whatif.no_step")}</p>
      ) : (
        <ActionTable steps={changed} head={t("wholebook.col.action")} caption={t("wholebook.now.caption", { currency })} hook="now-steps" {...common} />
      )}
      {gone.length > 0 && (
        <details className="wb-group" data-whole-book="gone" open={changed.length === 0}>
          <summary className="wb-text">{t("wholebook.whatif.gone_count", { count: gone.length })}</summary>
          <ActionTable steps={gone} head={t("wholebook.whatif.gone")} caption={t("wholebook.whatif.gone")} hook="gone-steps" {...common} />
        </details>
      )}
      <StepGroup summary={t("wholebook.whatif.stand", { count: stand.length })} hook="stand" steps={stand} head={t("wholebook.col.action")} {...common} />
    </div>
  );
}

// ---------------------------------------------------------------- left open

function CashOutTable({ rows, currency, t, language }: { rows: readonly WholeBookImbalanceDTO[]; currency: string; t: Translate; language: string }) {
  const ranges = cashOutRanges(rows);
  return (
    <div className="wb-scroll">
      <table className="wb-table" data-whole-book="cash-out-days">
        <caption className="ds-visually-hidden">{t("wholebook.cash_out.by_day")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("wholebook.col.day")}</th>
            <th scope="col">{t("wholebook.col.hub")}</th>
            <th scope="col" className="wb-num">{t("wholebook.col.left")}</th>
            <th scope="col" className="wb-num wb-p2">{t("wholebook.col.price")}</th>
            <th scope="col" className="wb-num">{t("wholebook.col.amount")}</th>
          </tr>
        </thead>
        <tbody>
          {ranges.map(({ first, last, rows: count, row }) => (
            <tr key={`${row.node}|${row.side}|${first}`} data-whole-book={`cash-out-${row.side}`}>
              <td>{daySpan(first, last, language)}</td>
              <td>{row.node}</td>
              <td className="wb-num">
                {t(`wholebook.side.${row.side}`)} {quantityText(row.mwh_per_day, first, last)}
              </td>
              <td className="wb-num wb-p2">{priceText(row.price_per_mwh)}</td>
              <td className="wb-num">{count > 1 ? t("wholebook.each_day", { value: signedMoney(row.amount, currency) }) : signedMoney(row.amount, currency)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The line that says what is left to cash-out in total: the run's own totals by side, else its MWh. */
function cashOutSummary(best: Pick<WholeBookOptionDTO, "cash_out" | "imbalance_mwh">, currency: string, t: Translate): string {
  const totals = best.cash_out;
  if (!totals) return t("wholebook.cash_out.total", { quantity: stockText(best.imbalance_mwh ?? 0) });
  const parts = [];
  if (totals.long_mwh > 0.5) parts.push(t("wholebook.cash_out.long_total", { quantity: stockText(totals.long_mwh), amount: moneyText(totals.received, currency) }));
  if (totals.short_mwh > 0.5) parts.push(t("wholebook.cash_out.short_total", { quantity: stockText(totals.short_mwh), amount: moneyText(totals.paid, currency) }));
  return `${t("wholebook.cash_out.head")} ${parts.join("; ")}`;
}

/**
 * What the best plan still leaves open: firm gas short and gas with no place as one small table,
 * then what is left to cash-out (its totals in one line, the gas days on demand). `cashOut` is
 * the cash-out to list here (a what-if lists the days beside its added cargo elsewhere).
 */
export function Exceptions({ best, currency, t, language, cashOut }: { best: WholeBookOptionDTO; currency: string; t: Translate; language: string; cashOut?: readonly WholeBookImbalanceDTO[] }) {
  const cashed = cashOut ?? best.imbalances ?? [];
  const anyCash = (best.imbalances ?? []).length > 0;
  if (best.shortfalls.length === 0 && best.unplaced.length === 0 && !anyCash) return null;
  return (
    <div className="wb-section" data-whole-book="exceptions">
      <Head>{t("wholebook.open.title")}</Head>
      {(best.shortfalls.length > 0 || best.unplaced.length > 0) && (
        <div className="wb-scroll">
          <table className="wb-table" data-whole-book="open-lines">
            <caption className="ds-visually-hidden">{t("wholebook.open.title")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("wholebook.col.what")}</th>
                <th scope="col">{t("wholebook.col.day")}</th>
                <th scope="col" className="wb-num">{t("wholebook.col.quantity")}</th>
                <th scope="col" className="wb-num">{t("wholebook.col.amount")}</th>
              </tr>
            </thead>
            <tbody>
              {best.shortfalls.map((item) => (
                <tr key={`${item.outflow_id}|${item.first_day}`} data-whole-book="short">
                  <th scope="row" className="wb-name">
                    {t("wholebook.open.short")} <span className="wb-meta muted">{item.label || item.outflow_id}</span>
                  </th>
                  <td>{daySpan(item.first_day, item.last_day, language)}</td>
                  <td className="wb-num">{quantityText(item.mwh_per_day, item.first_day, item.last_day)}</td>
                  <td className="wb-num">{item.amount === null ? <span className="wb-meta muted">{t("wholebook.short_no_penalty")}</span> : signedMoney(item.amount, currency)}</td>
                </tr>
              ))}
              {best.unplaced.map((item) => (
                <tr key={`${item.node}|${item.first_day}`} data-whole-book="unplaced">
                  <th scope="row" className="wb-name">
                    {t(item.terminal ? "wholebook.open.no_place" : "wholebook.open.unplaced")} <span className="wb-meta muted">{item.terminal ?? item.node}</span>
                    {item.terminal && <span className="wb-meta muted">{t("wholebook.no_place_why")}</span>}
                  </th>
                  <td>{daySpan(item.first_day, item.last_day, language)}</td>
                  <td className="wb-num">{quantityText(item.mwh_per_day, item.first_day, item.last_day)}</td>
                  <td className="wb-num" />
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {anyCash && <p className="wb-text" data-whole-book="cash-out">{cashOutSummary(best, currency, t)}</p>}
      {cashed.length > 0 && (
        <details className="wb-group" data-whole-book="cash-out-group">
          <summary className="wb-text">{t("wholebook.cash_out.by_day")}</summary>
          <CashOutTable rows={cashed} currency={currency} t={t} language={language} />
        </details>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- open position

/**
 * The open position after the plan, by hub and month: what the plan leaves at prices not fixed
 * yet, the paper hedges against it and what stays open, each as the server gives it.
 */
export function Hedges({ hedges, currency, t, language }: { hedges: readonly WholeBookHedgeDTO[] | undefined; currency: string; t: Translate; language: string }) {
  const rows = positionRows(hedges);
  if (rows.length === 0) return null;
  return (
    <div className="wb-section" data-whole-book="hedges">
      <Head>{t("wholebook.position.title")}</Head>
      <div className="wb-scroll">
        <table className="wb-table" data-whole-book="position">
          <caption className="ds-visually-hidden">{t("wholebook.position.title")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("wholebook.col.hub")}</th>
              <th scope="col">{t("wholebook.col.period")}</th>
              <th scope="col" className="wb-num wb-p2">{t("wholebook.col.exposure")}</th>
              <th scope="col" className="wb-num wb-p2">{t("wholebook.col.hedged")}</th>
              <th scope="col" className="wb-num">{t("wholebook.col.open")}</th>
              <th scope="col">{t("wholebook.col.state")}</th>
              <th scope="col" className="wb-num wb-p3">{t("wholebook.col.close")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={`${row.hub}|${row.month}`} data-whole-book={`hedge-${row.state}`}>
                <th scope="row" className="wb-name" title={row.hedges.map((item) => `${item.label} ${signedMwh(item.mwh)}`).join("; ") || undefined}>
                  {row.hub}
                </th>
                <td>{daySpan(row.first_day, row.last_day, language)}</td>
                <td className="wb-num wb-p2">{signedMwh(row.exposure_mwh)}</td>
                <td className="wb-num wb-p2">{signedMwh(row.hedged_mwh)}</td>
                <td className="wb-num">{signedMwh(row.open_mwh)}</td>
                <td>
                  <span className="wb-meta">{row.state === "over" ? t("wholebook.position.over", { quantity: stockText(row.excess_mwh) }) : t(`wholebook.position.${row.state}`)}</span>
                </td>
                <td className="wb-num wb-p3">
                  {row.close ? (
                    <>
                      {t(`wholebook.position.close_${row.close.side}`, { quantity: stockText(row.close.mwh) })}
                      {row.close.cost !== null && <span className="wb-meta muted">{t("wholebook.hedge_cost", { amount: moneyText(row.close.cost, currency) })}</span>}
                    </>
                  ) : (
                    "–"
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- schedules

/**
 * An added cargo by gas day: what the best plan sends out, what its tank holds after, and what is
 * left to cash-out at its hub that day, with consecutive identical days as one range row. The
 * cash-out not shown here (`cargoDays(...).rest`) is listed with what the plan leaves open.
 */
export function CargoDays({ change, imbalances, currency, t, language }: { change: WholeBookAppliedChangeDTO; imbalances: readonly WholeBookImbalanceDTO[] | undefined; currency: string; t: Translate; language: string }) {
  const { ranges } = cargoDays(change, imbalances);
  if (ranges.length === 0) return null;
  const anyCash = ranges.some((range) => range.row.cashOut !== null);
  // A span the server gave is said once, on the first range beside it: one number, one place.
  const said = new Set<WholeBookImbalanceDTO>();
  return (
    <div className="wb-section" data-whole-book="added-cargo-planned">
      <Head>{t("wholebook.whatif.cargo.planned_title", { name: change.label })}</Head>
      <div className="wb-scroll">
        <table className="wb-table" data-whole-book="cargo-days">
          <caption className="ds-visually-hidden">{t("wholebook.whatif.cargo.planned_title", { name: change.label })}</caption>
          <thead>
            <tr>
              <th scope="col">{t("wholebook.col.day")}</th>
              <th scope="col" className="wb-num">{t("wholebook.col.send_out")}</th>
              <th scope="col" className="wb-num wb-p2">{t("wholebook.col.tank")}</th>
              {anyCash && <th scope="col" className="wb-num">{t("wholebook.col.left")}</th>}
              {anyCash && <th scope="col" className="wb-num wb-p3">{t("wholebook.col.price")}</th>}
              {anyCash && <th scope="col" className="wb-num">{t("wholebook.col.amount")}</th>}
            </tr>
          </thead>
          <tbody>
            {ranges.map(({ first, last, rows, row, end }) => {
              const cash = row.cashOut;
              // A span the server gave keeps its own amount: over this range exactly, else said with its own days.
              const repeat = cash !== null && said.has(cash);
              if (cash) said.add(cash);
              const amount = !cash || repeat
                ? ""
                : cash.first_day !== cash.last_day
                  ? cash.first_day === first && cash.last_day === last
                    ? signedMoney(cash.amount, currency)
                    : t("wholebook.over_days", { amount: signedMoney(cash.amount, currency), days: daySpan(cash.first_day, cash.last_day, language) })
                  : rows > 1
                    ? t("wholebook.each_day", { value: signedMoney(cash.amount, currency) })
                    : signedMoney(cash.amount, currency);
              return (
                <tr key={first} data-days={rows}>
                  <td>{daySpan(first, last, language)}</td>
                  <td className="wb-num">{quantityText(row.sendOutMwh, first, last)}</td>
                  <td className="wb-num wb-p2">{stockText(end.tankMwh)}</td>
                  {anyCash && <td className="wb-num">{cash ? `${t(`wholebook.side.${cash.side}`)} ${quantityText(cash.mwh_per_day, first, last)}` : "–"}</td>}
                  {anyCash && <td className="wb-num wb-p3">{cash ? priceText(cash.price_per_mwh) : ""}</td>}
                  {anyCash && <td className="wb-num">{amount}</td>}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** Each LNG terminal's send-out over the plan's gas days beside the cargo plan, and its tank after (the server's spans). */
export function SendOutTable({ rows, t, language }: { rows: readonly WholeBookSendOutDTO[] | undefined; t: Translate; language: string }) {
  if (!rows || rows.length === 0) return null;
  const sorted = [...rows].sort((a, b) => a.label.localeCompare(b.label) || a.day.localeCompare(b.day));
  return (
    <div className="wb-section" data-whole-book="send-out">
      <Head>{t("wholebook.schedule.send_out")}</Head>
      <div className="wb-scroll">
        <table className="wb-table">
          <caption className="ds-visually-hidden">{t("wholebook.schedule.send_out")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("wholebook.col.terminal")}</th>
              <th scope="col">{t("wholebook.col.day")}</th>
              <th scope="col" className="wb-num">{t("wholebook.col.send_out")}</th>
              <th scope="col" className="wb-num wb-p2">{t("wholebook.col.cargo_plan")}</th>
              <th scope="col" className="wb-num wb-p3">{t("wholebook.col.tank")}</th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((row) => (
              <tr key={`${row.terminal}|${row.day}`}>
                <th scope="row" className="wb-name">{row.label}</th>
                <td>{daySpan(row.day, row.last_day, language)}</td>
                <td className="wb-num">{quantityText(row.mwh, row.day, row.last_day)}</td>
                <td className="wb-num wb-p2">{quantityText(row.scheduled_mwh, row.day, row.last_day)}</td>
                <td className="wb-num wb-p3">{stockText(row.stock_mwh)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** A plan's flows by route and span of gas days (the server's spans). */
export function FlowTable({ flows, t, language }: { flows: readonly WholeBookFlowDTO[]; t: Translate; language: string }) {
  if (flows.length === 0) return null;
  const sorted = [...flows].sort((a, b) => a.label.localeCompare(b.label) || a.day.localeCompare(b.day));
  return (
    <div className="wb-section" data-whole-book="flows">
      <Head>{t("wholebook.flows.title")}</Head>
      <div className="wb-scroll">
        <table className="wb-table">
          <caption className="ds-visually-hidden">{t("wholebook.flows.title")}</caption>
          <thead>
            <tr>
              <th scope="col">{t("wholebook.col.route")}</th>
              <th scope="col">{t("wholebook.col.day")}</th>
              <th scope="col" className="wb-num">{t("wholebook.col.quantity")}</th>
            </tr>
          </thead>
          <tbody>
            {sorted.map((flow) => (
              <tr key={`${flow.route}|${flow.day}`}>
                <th scope="row" className="wb-name">
                  {flow.label}
                  {!flow.flow_charge_held && <span className="wb-meta muted">{t("wholebook.flow_no_charge")}</span>}
                </th>
                <td>{daySpan(flow.day, flow.last_day, language)}</td>
                <td className="wb-num">{quantityText(flow.mwh, flow.day, flow.last_day)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** What was read and assumed, collapsed at the bottom: as of when, simulated or not, what was left out. */
export function Assumptions({ lines, notes, t }: { lines: readonly string[]; notes: readonly ReactNode[]; t: Translate }) {
  if (lines.length === 0 && notes.length === 0) return null;
  return (
    <details className="wb-group wb-note muted" data-whole-book="notes">
      <summary>{t("wholebook.notes")}</summary>
      {notes.map((note, index) => (
        <p key={index}>{note}</p>
      ))}
      {lines.length > 0 && (
        <ul>
          {lines.map((text) => (
            <li key={text}>{text}</li>
          ))}
        </ul>
      )}
    </details>
  );
}
