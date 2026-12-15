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
import { parseArrival, parseVolume, type CargoQuestion } from "@/app/answer/cargoQuestion";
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

function understoodLine(question: CargoQuestion, t: Translate): string {
  return understoodParts(question).map((part) => answerText(part.text, t)).join(" · ");
}

interface CargoRowProps {
  question: CargoQuestion;
  active: boolean;
  onHover: () => void;
  onChoose: () => void;
}

/** The leading row for a cargo question: what was understood, and Enter to price it. */
export function CargoRow({ question, active, onHover, onChoose }: CargoRowProps) {
  const { t } = useTranslation();
  const missing = [question.term ? null : "term", question.volume ? null : "volume", question.arrival ? null : "arrival"].filter(Boolean) as string[];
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
          <span className="answer-label">{t("answer.cargo.understood", { parts: understoodLine(question, t) || "–" })}</span>
          <small className="answer-detail">
            {missing.length
              ? t("answer.cargo.missing", { fields: missing.map((field) => t(`answer.cargo.field.${field}`)).join(", ") })
              : t("answer.cargo.offer")}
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
function FieldEdit({ label, value, placeholder, onCommit }: { label: string; value: string; placeholder: string; onCommit: (text: string) => void }) {
  const [text, setText] = useState(value);
  return (
    <label className="cargo-answer-field">
      <span>{label}</span>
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
        <h2 id="cargo-answer-title">{state.text}</h2>
        <span className="answer-ask-basis">{t("answer.cargo.purpose")}</span>
      </header>

      <div className="cargo-answer-understood" data-cargo-understood="true">
        <span className="cargo-answer-caption">{t("answer.cargo.understood_label")}</span>
        <div role="group" aria-label={t("answer.cargo.field.term")} className="cargo-answer-terms">
          {(["DES", "FOB"] as const).map((term) => (
            <button key={term} type="button" aria-pressed={question.term === term} className="answer-ask-link" onClick={() => controller.update({ term })}>
              {term}
            </button>
          ))}
        </div>
        <FieldEdit
          key={`v-${question.volume?.typed ?? ""}`}
          label={t("answer.cargo.field.volume")}
          value={question.volume?.typed ?? ""}
          placeholder="140,000 m3"
          onCommit={(text) => controller.update({ volume: parseVolume(text) })}
        />
        <FieldEdit
          key={`a-${question.arrival?.typed ?? ""}`}
          label={t("answer.cargo.field.arrival")}
          value={question.arrival?.typed ?? ""}
          placeholder={t("answer.cargo.arrival_placeholder")}
          onCommit={(text) => controller.update({ arrival: parseArrival(text) })}
        />
        <FieldEdit
          key={`w-${question.terminals.join(",")}${question.region ?? ""}${question.hub ?? ""}`}
          label={t("answer.cargo.field.where")}
          value={question.terminals.length ? question.terminals.join(", ") : question.hub ?? question.region ?? ""}
          placeholder="NWE"
          onCommit={(text) => {
            const words = text.split(",").map((word) => word.trim()).filter(Boolean);
            const region = words.length === 1 && /^nwe$/i.test(words[0]) ? "NWE" : null;
            const hub = words.length === 1 && /^(TTF|NBP|THE|PEG|ZTP|ETF)$/.test(words[0]) ? words[0] : null;
            controller.update({ region, hub, terminals: region || hub ? [] : words });
          }}
        />
        {result && (
          <p className="cargo-answer-server" data-cargo-server-read="true">
            {t("answer.cargo.server_read", {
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
          {headline.state === "priced" && headline.break_even ? (
            <p className="cargo-answer-headline" data-cargo-headline="true">
              <strong>
                {t("answer.cargo.headline", {
                  terminal: headline.name,
                  hub: headline.hub,
                  eur: figure(headline.break_even.eur_mwh?.value ?? null),
                  usd: figure(headline.break_even.usd_mmbtu?.value ?? null),
                })}
              </strong>{" "}
              <Mark simulated={Boolean(headline.simulated)} />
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
