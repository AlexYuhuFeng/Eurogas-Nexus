/**
 * The answer bar's cargo question: the row ("Understood as …", Enter to price) and the panel
 * (each understood field editable, what is assumed, the server's answer: the best terminal's
 * break-even DES price, the ranked terminals, the chosen row's cost lines and the products
 * that priced its send-out days). Presentational: `useCargoAnswer` owns the state, and every
 * figure is the server's.
 */

import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { CargoHypotheticalDTO, CargoHypotheticalRowDTO, CargoWhatIfNoteDTO } from "@/api/client";
import type { CargoRangeEndDTO } from "@/api/cargoHypothetical";
import { parseArrival, parsePrice, parseVolume, type CargoQuestion } from "@/app/answer/cargoQuestion";
import type { CargoController } from "@/app/hooks/useCargoAnswer";
import {
  assumedParts,
  figure,
  panelRows,
  productsLine,
  selectedRow,
  understoodParts,
  whatIfOffer,
} from "@/app/model/cargoHypothetical";
import { formatGasDay } from "@/app/time/timeFormat";
import { answerText } from "@/components/AnswerBar";
import { WhatIfAnswer } from "@/components/operations/WholeBookWhatIf";
import { EmptyState } from "@/components/ui";
import "./CargoAnswer.css";

export const CARGO_ROW_ID = "palette-cargo";

type Translate = (key: string, options?: Record<string, unknown>) => string;

function understoodLine(question: CargoQuestion, t: Translate, language: string): string {
  return understoodParts(question, language).map((part) => answerText(part.text, t)).join(" · ");
}

interface CargoRowProps {
  question: CargoQuestion;
  active: boolean;
  onHover: () => void;
  onChoose: () => void;
}

/** The leading row for a cargo question: what was understood, and Enter to price it. */
export function CargoRow({ question, active, onHover, onChoose }: CargoRowProps) {
  const { t, i18n } = useTranslation();
  return (
    <li role="presentation">
      <div
        id={CARGO_ROW_ID}
        role="option"
        aria-selected={active}
        className={`answer-row answer-cargo-row${active ? " active" : ""}`}
        data-answer-kind="cargo"
        onMouseEnter={onHover}
        onClick={onChoose}
      >
        <span className="command-palette-group">{t("answer.tag.cargo")}</span>
        <div className="answer-sentence-block">
          <span className="answer-label">{t("answer.cargo.understood", { parts: understoodLine(question, t, i18n.language) || "–" })}</span>
          <small className="answer-detail">
            {t("answer.cargo.offer")}
          </small>
        </div>
        <span className="answer-hint">{t("answer.hint.cargo")}</span>
      </div>
    </li>
  );
}

interface CargoPanelProps {
  controller: CargoController;
  onOpenStudy: (result: CargoHypotheticalDTO) => void;
  onOpenReport: (text: string, question: CargoQuestion) => void;
}

function Mark({ simulated }: { simulated: boolean }) {
  const { t } = useTranslation();
  if (!simulated) return null;
  return <span className="ds-cell-mark" data-state="simulated" title={t("today.simulated_long")}>{t("today.simulated_short")}</span>;
}

/** One understood field, editable in place: a typed value read by the same parser. */
function FieldEdit({ label, value, placeholder, assumed = false, onCommit }: { label: string; value: string; placeholder: string; assumed?: boolean; onCommit: (text: string) => void }) {
  const { t } = useTranslation();
  const [text, setText] = useState(value);
  return (
    <label className="cargo-answer-field" data-assumed={assumed ? "true" : undefined}>
      <span>{label}{assumed && <em className="cargo-answer-assumed-tag">{t("answer.cargo.assumed_tag")}</em>}</span>
      <input
        type="text"
        value={text}
        placeholder={placeholder}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => { if (text !== value) onCommit(text); }}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            event.stopPropagation();
            onCommit(text);
          }
        }}
      />
    </label>
  );
}

function CostLines({ row }: { row: CargoHypotheticalRowDTO }) {
  const { t } = useTranslation();
  return (
    <table className="cargo-answer-table" data-cargo-cost-lines="true">
      <caption>{t("answer.cargo.cost_lines", { terminal: row.name })}</caption>
      <thead>
        <tr><th scope="col">{t("answer.cargo.col.item")}</th><th scope="col">{row.currency}/MWh</th><th scope="col">{t("answer.cargo.col.class")}</th><th scope="col">{t("answer.cargo.col.source")}</th></tr>
      </thead>
      <tbody>
        {row.cost_lines.map((line) => (
          <tr key={line.key} data-cost-line={line.key}>
            <td>{t(`answer.cargo.line.${line.key}`, { defaultValue: line.key })}</td>
            <td className="num">{figure(line.per_mwh, 4)}</td>
            <td>{line.input_class}</td>
            <td className="muted">{line.source}</td>
          </tr>
        ))}
        {row.not_held.map((item) => (
          <tr key={`not-${item.key}`} data-not-held={item.key}>
            <td>{t(`answer.cargo.line.${item.key}`, { defaultValue: item.key })}</td>
            <td className="num">–</td>
            <td>{t("answer.cargo.not_held")}</td>
            <td className="muted">{item.text}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function SendOut({ row }: { row: CargoHypotheticalRowDTO }) {
  const { t, i18n } = useTranslation();
  const segments = row.send_out.pricing?.segments ?? [];
  return (
    <table className="cargo-answer-table" data-cargo-send-out="true">
      <caption>{t("answer.cargo.send_out", { source: row.send_out.rate_source ?? "" })}</caption>
      <thead>
        <tr><th scope="col">{t("answer.cargo.col.product")}</th><th scope="col">{t("answer.cargo.col.days")}</th><th scope="col">{row.basis.unit}</th><th scope="col">{t("answer.cargo.col.source")}</th></tr>
      </thead>
      <tbody>
        {segments.map((segment) => (
          <tr key={`${segment.product}-${segment.first_day}`} data-product={segment.product}>
            <td>{segment.product}</td>
            <td>{formatGasDay(segment.first_day, i18n.language)}{segment.days > 1 ? ` – ${formatGasDay(segment.last_day, i18n.language)}` : ""}</td>
            <td className="num">{figure(segment.price)} <Mark simulated={segment.simulated} /></td>
            <td className="muted">{segment.source}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function WhatIfNotes({ notes, t }: { notes: readonly CargoWhatIfNoteDTO[]; t: Translate }) {
  if (!notes.length) return null;
  return (
    <ul className="cargo-answer-whatif-notes" data-cargo-whatif-notes="true">
      {notes.map((note) => (
        <li key={note.key} data-whatif-note={note.key}>
          {t(`answer.cargo.whatif.note.${note.key}`, { hub: note.hub ?? "", terminal: note.terminal ?? "", reason: note.reason ?? "", defaultValue: note.text })}
        </li>
      ))}
    </ul>
  );
}

/** The whole-book what-if of the chosen row's cargo, in place of the answer until Back. */
function WhatIfView({ controller, row }: { controller: CargoController; row: CargoHypotheticalRowDTO | null }) {
  const { t, i18n } = useTranslation();
  const view = controller.whatIf;
  if (view.status === "idle") return null;
  return (
    <div className="cargo-answer-whatif" data-cargo-whatif={view.status}>
      <div className="answer-ask-actions">
        <button type="button" className="answer-ask-link" onClick={controller.closeWhatIf}>{t("answer.cargo.whatif.back")}</button>
        <strong>{t("answer.cargo.whatif.title", { terminal: row?.name ?? "" })}</strong>
      </div>
      <WhatIfNotes notes={row?.what_if_notes ?? []} t={t} />
      {view.status === "running" && (
        <div className="answer-ask-progress" role="status">
          <span className="answer-ask-spinner" aria-hidden="true" />
          <span>{t("answer.cargo.whatif.running")}</span>
        </div>
      )}
      {view.status === "timeout" && (
        <div className="answer-ask-progress" role="alert" data-cargo-whatif-error="timeout">
          <span>{t("answer.cargo.whatif.error.timeout")}</span>
          <button type="button" className="answer-ask-link" onClick={() => controller.openWhatIf(view.terminalId)}>{t("answer.cargo.whatif.retry")}</button>
        </div>
      )}
      {view.status === "error" && (
        <div className="answer-ask-progress" role="alert" data-cargo-whatif-error={view.reason}>
          <span>{t(`answer.cargo.whatif.error.${view.reason}`)}{view.message ? ` ${view.message}` : ""}</span>
        </div>
      )}
      {view.status === "empty" && <EmptyState compact reason={t(`wholebook.whatif.empty.${view.code}`)} />}
      {view.status === "done" && <WhatIfAnswer found={view.found} t={t} language={i18n.language} nowMs={view.nowMs} />}
      <p className="answer-detail">{t("answer.cargo.whatif.decision_support")}</p>
    </div>
  );
}

/** "73.41 – 73.55", or one figure when both ends are the same. */
function figures(ends: { min: CargoRangeEndDTO; max: CargoRangeEndDTO }): string {
  return ends.min.value === ends.max.value ? figure(ends.min.value) : `${figure(ends.min.value)} – ${figure(ends.max.value)}`;
}

function endText(end: CargoRangeEndDTO, language: string): string {
  return `${figure(end.value)} ${end.name} (${end.hub}), ${formatGasDay(end.gas_day, language)}`;
}

/**
 * The answer first, as a range under stated assumptions: the server's lowest and highest
 * break-even over the terminals and arrival days it priced, where to regas (the best terminal and
 * the next few, each with its own figure), the window it priced and the margin range. Every figure
 * is the server's; this only arranges them.
 */
function RangeAnswer({ result, question, t, language }: { result: CargoHypotheticalDTO; question: CargoQuestion; t: Translate; language: string }) {
  const range = result.range;
  const where = result.where;
  const window = result.window;
  const ends = range?.break_even ?? null;
  return (
    <div className="cargo-answer-range" data-cargo-range={ends ? "true" : "none"}>
      {ends && range && (
        <p className="cargo-answer-headline" data-cargo-range-headline="true">
          <strong>
            {t("answer.cargo.range.best", {
              terminal: range.best?.name ?? "",
              hub: range.best?.hub ?? "",
              figures: figures(range.best?.ends ?? ends),
            })}
            {window
              ? t("answer.cargo.range.when_window", { from: formatGasDay(window.first_gas_day, language), to: formatGasDay(window.last_gas_day, language, true) })
              : t("answer.cargo.range.when_day", { day: formatGasDay(result.request.arrival.gas_day, language, true) })}
            <Mark simulated={range.simulated} />
          </strong>
          {range.others && (
            <small className="answer-detail" data-cargo-range-others="true">
              {t("answer.cargo.range.others", { figures: figures(range.others), count: range.others_terminals })} · {t("answer.cargo.range.low", { at: endText(range.others.min, language) })}
            </small>
          )}
          <small className="answer-detail">{t("answer.cargo.range.meaning")}</small>
          <small className="answer-detail" data-cargo-range-coverage="true">
            {t("answer.cargo.range.coverage", { priced: range.terminals, considered: range.considered })}
            {Object.keys(range.not_priced ?? {}).length > 0 && ` ${t("answer.cargo.range.not_priced", { reasons: Object.entries(range.not_priced).map(([reason, count]) => `${t(`answer.cargo.reason.${reason}`, { defaultValue: reason })} ×${count}`).join(", ") })}`}
            {" · "}{t("answer.cargo.range.under_assumptions")}
          </small>
        </p>
      )}
      {range && Object.entries(range.margin).map(([currency, margin]) => margin && (
        <p key={currency} className="answer-detail" data-cargo-range-margin={currency}>
          {t("answer.cargo.range.margin", { price: question.priceTyped ?? "", min: figure(margin.min.value), max: figure(margin.max.value), currency })}
        </p>
      ))}
      {question.intents.where && where?.name && (
        <p className="cargo-answer-headline" data-cargo-where="true">
          <strong>{t("answer.cargo.where.headline", { terminal: where.name, hub: where.hub })}</strong>
          <small className="answer-detail">
            {t("answer.cargo.where.ranked", { count: where.priced, considered: where.considered })}
            {where.ranked.length > 1 ? ` · ${t("answer.cargo.where.then", { others: where.ranked.slice(1, 5).map((row) => `${row.name} (${row.hub}) ${figure(row.break_even_eur_mwh)}`).join(", ") })}` : ""}
            {where.no_winner ? ` · ${t("answer.cargo.no_winner")}` : ""}
          </small>
        </p>
      )}
      {window && (
        <p className="answer-detail" data-cargo-window="true">
          {t("answer.cargo.window.read", { priced: window.priced_days.map((day) => formatGasDay(day, language)).join(", ") })}
          {window.capped ? ` ${t("answer.cargo.window.capped", { requested: window.requested_days, max: window.max_days })}` : ""}
          {window.best_changes ? ` ${t("answer.cargo.window.best_changes", { terminal: window.last_day.headline.name ?? "", day: formatGasDay(window.last_day.gas_day, language) })}` : ""}
        </p>
      )}
    </div>
  );
}

/** The cargo question's panel: edit what was understood, see the server's answer. */
export function CargoPanel({ controller, onOpenStudy, onOpenReport }: CargoPanelProps) {
  const { t, i18n } = useTranslation();
  const state = controller.state;
  if (state.status === "idle") return null;
  const question = state.question;
  const result = state.status === "done" ? state.result : null;
  const chosen = state.status === "done" ? selectedRow(state.result, state.chosen) : null;
  const rows = result ? panelRows(result) : null;
  const headline = result?.headline;
  const action = result ? whatIfOffer(result, chosen, controller.permissions) : null;
  const whatIfOpen = controller.whatIf.status !== "idle";
  return (
    <section className="answer-ask-panel cargo-answer-panel" aria-labelledby="cargo-answer-title" aria-busy={state.status === "running"} data-cargo-panel={state.status}>
      <header className="answer-ask-head">
        <h2 id="cargo-answer-title">{t(question.intents.where ? (question.intents.price ? "answer.cargo.title.both" : "answer.cargo.title.where") : "answer.cargo.title.price")}</h2>
        <span className="answer-ask-basis">{t("answer.cargo.purpose")}</span>
        <small className="answer-detail" data-cargo-question="true">{state.text.slice(0, 300)}</small>
      </header>

      <div className="cargo-answer-understood" data-cargo-understood="true">
        <span className="cargo-answer-caption">{t("answer.cargo.understood_label")}</span>
        <div className="cargo-answer-field cargo-answer-term" data-assumed={question.termAssumed ? "true" : undefined}>
          <span>{t("answer.cargo.field.term_short")}{question.termAssumed && <em className="cargo-answer-assumed-tag">{t("answer.cargo.assumed_tag")}</em>}</span>
          <div role="group" aria-label={t("answer.cargo.field.term")} className="cargo-answer-terms">
            {(["DES", "FOB"] as const).map((term) => (
              <button key={term} type="button" aria-pressed={question.term === term} className="answer-ask-link" onClick={() => controller.update({ term, termAssumed: false })}>
                {term}
              </button>
            ))}
          </div>
          {question.termAssumed && <small className="answer-detail" data-cargo-term-assumed="true">{t("answer.cargo.term_assumed", { term: question.term ?? "DES" })}</small>}
        </div>
        <FieldEdit
          key={`v-${question.volume?.typed ?? ""}`}
          label={t("answer.cargo.field.volume")}
          assumed={!question.volume}
          value={question.volume?.typed ?? ""}
          placeholder={t("answer.cargo.volume_placeholder")}
          onCommit={(text) => controller.update({ volume: parseVolume(text) })}
        />
        <FieldEdit
          key={`a-${question.arrival?.typed ?? ""}`}
          label={t("answer.cargo.field.arrival")}
          assumed={!question.arrival}
          value={question.arrival?.typed ?? ""}
          placeholder={t("answer.cargo.arrival_placeholder")}
          onCommit={(text) => controller.update({ arrival: parseArrival(text, new Date(), true) })}
        />
        <FieldEdit
          key={`w-${question.terminals.join(",")}${question.region ?? ""}${question.hub ?? ""}`}
          label={t("answer.cargo.field.where")}
          assumed={!question.region && !question.hub && !question.terminals.length}
          value={question.terminals.length ? question.terminals.join(", ") : question.hub ?? question.region ?? t(question.intents.where ? "answer.cargo.where_all" : "answer.cargo.where_default")}
          placeholder={t("answer.cargo.where_all")}
          onCommit={(text) => {
            const words = text.split(",").map((word) => word.trim()).filter(Boolean);
            const everything = words.length === 0 || (words.length === 1 && /^(?:all|every|any|europe|european|全部|所有|欧洲)/i.test(words[0]));
            const region = words.length === 1 && /^nwe$/i.test(words[0]) ? "NWE" : everything ? (words.length ? "ALL" : null) : null;
            const hub = words.length === 1 && /^(TTF|NBP|THE|PEG|ZTP|ETF)$/.test(words[0]) ? words[0] : null;
            controller.update({ region, hub, terminals: region || hub || everything ? [] : words });
          }}
        />
        <FieldEdit
          key={`p-${question.priceTyped ?? ""}`}
          label={t("answer.cargo.field.price")}
          value={question.priceTyped ?? ""}
          placeholder={t("answer.cargo.price_placeholder")}
          onCommit={(text) => {
            const offered = text.trim() ? parsePrice(/^(?:at|@|for|priced)\b/i.test(text.trim()) ? text : `at ${text}`) : null;
            controller.update({ price: offered?.price ?? null, priceTyped: offered?.typed ?? null });
          }}
        />
        {result && (
          <p className="cargo-answer-server" data-cargo-server-read="true">
            {result.window
              ? t("answer.cargo.server_read_window", {
                  term: result.request.delivery_term,
                  mwh: figure(result.request.energy_mwh, 0),
                  from: formatGasDay(result.window.first_gas_day, i18n.language),
                  to: formatGasDay(result.window.last_gas_day, i18n.language, true),
                  days: result.window.days,
                  terminals: result.request.terminals.length,
                })
              : t("answer.cargo.server_read", {
                  term: result.request.delivery_term,
                  mwh: figure(result.request.energy_mwh, 0),
                  day: formatGasDay(result.request.arrival.gas_day, i18n.language, true),
                  terminals: result.request.terminals.length,
                })}
            {result.request.unresolved_terminals.length > 0 && ` ${t("answer.cargo.unresolved", { names: result.request.unresolved_terminals.join(", ") })}`}
          </p>
        )}
      </div>

      {state.status === "editing" && (
        <p className="answer-ask-note" role="status" data-cargo-missing={state.missing.join(" ")}>
          {t("answer.cargo.missing", { fields: state.missing.map((field) => t(`answer.cargo.field.${field}`)).join(", ") })}
        </p>
      )}
      {state.status === "running" && (
        <div className="answer-ask-progress" role="status">
          <span className="answer-ask-spinner" aria-hidden="true" />
          <span>{t("answer.cargo.running")}</span>
          <button type="button" className="answer-ask-link" onClick={controller.close}>{t("answer.ask.cancel")}</button>
        </div>
      )}
      {state.status === "error" && (
        <div className="answer-ask-progress" role="alert" data-cargo-error={state.reason}>
          <span>{t(`answer.cargo.error.${state.reason}`)}{state.message ? ` ${state.message}` : ""}</span>
          {state.reason === "failed" && <button type="button" className="answer-ask-link" onClick={controller.retry}>{t("answer.ask.retry")}</button>}
        </div>
      )}

      {result && headline && whatIfOpen && <WhatIfView controller={controller} row={result.rows.find((row) => row.terminal_id === (controller.whatIf.status === "idle" ? "" : controller.whatIf.terminalId)) ?? null} />}
      {result && headline && !whatIfOpen && (
        <>
          <RangeAnswer result={result} question={question} t={t} language={i18n.language} />
          {headline.state === "priced" && headline.break_even ? (
            <p className="cargo-answer-headline" data-cargo-headline="true">
              <strong>
                {t("answer.cargo.price_label")}{" "}
                {t("answer.cargo.headline", {
                  terminal: headline.name,
                  hub: headline.hub,
                  eur: figure(headline.break_even.eur_mwh?.value ?? null),
                  usd: figure(headline.break_even.usd_mmbtu?.value ?? null),
                })}
                <Mark simulated={Boolean(headline.simulated)} />
              </strong>
              <small className="answer-detail">
                {t("answer.cargo.basis", { products: productsLine(rows?.priced[0] ?? null) })}
                {headline.break_even.usd_mmbtu?.rate_source ? ` · ${t("answer.cargo.fx", { rate: headline.break_even.usd_mmbtu.rate, source: headline.break_even.usd_mmbtu.rate_source })}` : ""}
                {headline.margin ? ` · ${t("answer.cargo.margin", { margin: figure(headline.margin.per_mwh), currency: headline.margin.currency })}` : ""}
                {headline.no_winner ? ` · ${t("answer.cargo.no_winner")}` : ""}
              </small>
            </p>
          ) : (
            <p className="answer-ask-note" role="status">{t("answer.cargo.none_priced", { reason: headline.reason ?? "" })}</p>
          )}
          <p className="answer-ask-note" data-cargo-narrow="true">{t("answer.cargo.narrow")}</p>
          {rows && rows.priced.length > 0 && (
            <div className="cargo-answer-scroll" tabIndex={0} aria-label={t("answer.cargo.ranked")}>
              <table className="cargo-answer-table" data-cargo-ranked="true">
                <caption>{t("answer.cargo.ranked")}</caption>
                <thead>
                  <tr>
                    <th scope="col">#</th>
                    <th scope="col">{t("answer.cargo.col.terminal")}</th>
                    <th scope="col">{t("answer.cargo.col.hub")}</th>
                    <th scope="col">{t("answer.cargo.col.sent_out")}</th>
                    <th scope="col">{t("answer.cargo.col.break_even_eur")}</th>
                    <th scope="col">{t("answer.cargo.col.break_even_usd")}</th>
                    {result.request.price_offered && <th scope="col">{t("answer.cargo.col.margin")}</th>}
                    <th scope="col">{t("answer.cargo.whatif.col")}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.priced.map((row) => (
                    <tr key={row.terminal_id} data-terminal={row.terminal_id} aria-selected={chosen?.terminal_id === row.terminal_id}>
                      <td>{row.rank}</td>
                      <td>
                        <button type="button" className="answer-ask-link" onClick={() => controller.choose(row.terminal_id)}>{row.name}</button>
                      </td>
                      <td>{row.hub}</td>
                      <td className="num">{figure(row.delivered.sent_out_mwh, 0)}</td>
                      <td className="num">{figure(row.break_even?.eur_mwh?.value ?? null)} <Mark simulated={row.simulated} /></td>
                      <td className="num">{figure(row.break_even?.usd_mmbtu?.value ?? null)}</td>
                      {result.request.price_offered && <td className="num">{figure(row.margin?.per_mwh ?? null)} {row.margin?.currency}</td>}
                      <td data-whatif-at={row.what_if_at?.kind ?? "none"}>
                        {row.what_if_at
                          ? t(`answer.cargo.whatif.at.${row.what_if_at.kind}`, { hub: row.hub })
                          : t("answer.cargo.whatif.at.none", { hub: row.hub })}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {chosen && <CostLines row={chosen} />}
          {chosen && <SendOut row={chosen} />}
          <details className="answer-ask-facts" data-cargo-assumed="true" open>
            <summary>{t("answer.cargo.assumed", { count: result.assumptions.length })}</summary>
            <ul>{result.assumptions.map((item) => <li key={item.key}><span>{item.text}</span>{item.override && <small>{item.override}</small>}</li>)}</ul>
          </details>
          {(result.excluded.length > 0 || (rows?.unpriced.length ?? 0) > 0) && (
            <details className="answer-ask-facts" data-cargo-left-out="true">
              <summary>{t("answer.cargo.left_out", { count: [...result.excluded, ...(rows?.unpriced ?? [])].length })}</summary>
              <ul>
                {result.excluded.map((item) => <li key={item.terminal_id}><span>{item.name}</span><small>{t(`answer.cargo.reason.${item.reason}`, { defaultValue: item.reason })} · {item.detail}</small></li>)}
                {rows?.unpriced.map((row) => <li key={row.terminal_id}><span>{row.name}</span><small>{t(`answer.cargo.reason.${row.reason ?? "not_priced"}`, { defaultValue: row.reason ?? "" })}</small></li>)}
              </ul>
            </details>
          )}
          <p className="answer-detail">{t("answer.as_of", { as_of: result.as_of_utc.slice(0, 16).replace("T", " ") })} UTC · {t("answer.cargo.decision_support")}</p>
          <div className="answer-ask-actions">
            <button type="button" className="answer-ask-link" onClick={() => onOpenStudy(result)}>{t("answer.cargo.open_study")}</button>
            <button type="button" className="answer-ask-link" onClick={() => onOpenReport(state.text, question)}>{t("answer.cargo.open_report")}</button>
            {action && (
              <button
                type="button"
                className="answer-ask-link"
                data-cargo-whatif-action={action.state}
                disabled={action.state !== "ready"}
                aria-describedby={action.state !== "ready" ? "cargo-whatif-reason" : undefined}
                onClick={() => action.state === "ready" && controller.openWhatIf(action.row.terminal_id)}
              >
                {t("answer.cargo.whatif.open")}
              </button>
            )}
          </div>
          {action && action.state === "ready" && action.instead && (
            <p className="answer-detail" data-cargo-whatif-instead={action.row.terminal_id}>
              {t("answer.cargo.whatif.instead", { from: action.instead.name, fromHub: action.instead.hub, to: action.row.name, toHub: action.row.hub, rank: action.row.rank ?? "" })}
            </p>
          )}
          {action && action.state === "blocked" && (
            <p id="cargo-whatif-reason" className="answer-detail" data-cargo-whatif-reason={action.reason}>
              {t(`answer.cargo.whatif.blocked.${action.reason}`)}
            </p>
          )}
          {action && <WhatIfNotes notes={action.notes} t={t} />}
        </>
      )}
      {!result && (
        <details className="answer-ask-facts">
          <summary>{t("answer.cargo.assumed_before")}</summary>
          <ul>{assumedParts(question).map((item) => <li key={item.key}><span>{answerText(item, t)}</span></li>)}</ul>
        </details>
      )}
    </section>
  );
}
