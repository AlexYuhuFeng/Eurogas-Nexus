/** The operations screen's review sheet: the sheet body, the review record and the printable document. */

import { useMemo, useRef, useState } from "react";
import {
  api,
  type OperationsHubDTO,
  type OperationsRowDTO,
  type OperationsTimelineDTO,
} from "@/api/client";
import {
  batchItems,
  batchOutcome,
  hubAndPoint,
  hubZone,
  localDayWithYear,
  localHubTime,
  linesToRecord,
  quantityText,
  reviewLines,
  sheetTable,
  statusWord,
  wordTone,
  type BatchItem,
  type BatchLineOutcome,
  type InstructionSheet,
  type ReviewLine,
  type SheetLine,
  type SheetWords,
} from "@/app/model/operationsModel";
import i18n from "i18next";
import { clockText, type CountdownWords } from "@/components/ui/countdownModel";
import {
  Button,
  StepSequence,
  useCountdownWords,
  showToast,
} from "@/components/ui";
import { OpsTarget, Translate } from "./operationsShared";
import { SimTag } from "./OperationsTables";


export function SheetBody({ sheet, t, nowMs, words, canRecord, awaiting, limit, onOpenSheet, onReview }: {
  sheet: InstructionSheet;
  t: Translate;
  nowMs: number;
  words: CountdownWords;
  canRecord: boolean;
  awaiting: boolean;
  limit: number;
  onOpenSheet: () => void;
  onReview: (target: "sent" | "confirmed") => void;
}) {
  const toSend = linesToRecord(sheet, "sent");
  const toConfirm = linesToRecord(sheet, "confirmed");
  if (sheet.stage === "empty") return <p className="nx-quiet">{t("ops.sheet.nothing")}</p>;
  // Lines needing the trader first (a mismatch, to instruct), then the rest; the list ends on a
  // whole line with "N more" (the full sheet opens in the drawer).
  const ordered = [...sheet.lines].sort((a, b) => sheetRank(a) - sheetRank(b));
  const shown = ordered.slice(0, limit);
  const more = sheet.lines.length - shown.length;
  const manual = sheet.lastManual;
  const manualAt = manual ? clockText(Date.parse(manual.atUtc), nowMs, hubZone(manual.hub), words) : "";
  // The Sent step is current only once something is sent; "by a person" names them when known.
  const sentState = sheet.sent === 0 ? "todo" : sheet.toInstruct > 0 ? "now" : "done";
  const sentDetail = sheet.sent === 0
    ? t("ops.sheet.step.sent_none", { count: sheet.toInstruct })
    : manual
      ? t("ops.sheet.step.sent_by", { by: manual.by, at: manualAt, sent: sheet.sent, count: sheet.lines.length })
      : t("ops.sheet.step.sent_some", { sent: sheet.sent, count: sheet.lines.length });
  return (
    <div className="ops-sheet-body">
      <div className="ops-sheet-scroll" tabIndex={0} role="region" aria-label={t("ops.sheet.steps")}>
      <StepSequence
        label={t("ops.sheet.steps")}
        steps={[
          { id: "prepared", title: t("ops.sheet.step.prepared"), detail: t("ops.sheet.step.prepared_detail", { count: sheet.lines.length }), state: "done" },
          { id: "sent", title: t("ops.sheet.step.sent"), detail: sentDetail, state: sentState },
          { id: "confirmed", title: t("ops.sheet.step.confirmed"), detail: t("ops.sheet.step.confirmed_detail", { confirmed: sheet.confirmed, count: sheet.lines.length }), state: sheet.stage === "confirmed" ? "done" : sheet.stage === "sent" ? "now" : "locked" },
        ]}
      />
      <ul className="ops-sheet-lines" data-ops-sheet="">
        {shown.map((line) => {
          const word = statusWord(line.status);
          const zone = hubZone(line.hub);
          return (
            <li key={`${line.ref}:${line.step}`} data-status={line.status} data-mismatch={line.mismatch?.over_tolerance ? "true" : undefined}>
              <span className="ops-sheet-what">
                <span>{sheetLineLabel(line, t)}{line.simulated ? <SimTag t={t} /> : null}</span>
                <span className="nx-meta">{hubAndPoint(line.hub, line.point)}{line.origin === "manual" && line.by && line.atUtc ? ` · ${t("ops.sheet.by", { by: line.by, at: clockText(Date.parse(line.atUtc), nowMs, zone, words) })}` : line.origin === "import" && line.atUtc ? ` · ${line.by ? t("ops.sheet.by_import", { by: line.by, at: clockText(Date.parse(line.atUtc), nowMs, zone, words) }) : t("ops.sheet.by_agent", { at: clockText(Date.parse(line.atUtc), nowMs, zone, words) })}` : ""}</span>
                {line.mismatch?.over_tolerance && line.nominated !== null ? <span className="ops-tone-attn">{t("ops.mismatch.short", { nominated: quantityText(line.nominated, line.unit, false), expected: quantityText(line.quantity.value, line.unit, false), unit: line.unit })}</span> : null}
              </span>
              <span className="ops-num ops-qty">{quantityText(line.quantity.value, line.unit, false)} <span className="nx-meta">{line.unit}</span></span>
              <span className={`ops-word ops-tone-${wordTone(word)}`}>{word ? t(`ops.word.${word}`) : line.status}</span>
            </li>
          );
        })}
      </ul>
      {more > 0 ? <p className="nx-meta ops-more" data-more={more}>{t("ops.more", { count: more })}</p> : null}
      {sheet.trades.length ? <p className="nx-meta">{t("ops.sheet.trades", { hubs: [...new Set(sheet.trades.map((trade) => trade.hub))].map((hub) => `${hub} ${t("ops.sheet.trade_count", { count: sheet.trades.filter((trade) => trade.hub === hub).reduce((total, trade) => total + trade.trades, 0) })}`).join(" · ") })}</p> : null}
      {sheet.offSheet.length ? <p className="nx-meta" data-ops-off-sheet={sheet.offSheet.length}>{t("ops.sheet.not_on_sheet", { count: sheet.offSheet.length })}</p> : null}
      {manual ? <p className="nx-meta" data-ops-colleague="">{t("ops.sheet.last_manual", { by: manual.by, at: manualAt })}</p> : null}
      </div>
      {awaiting ? <p className="nx-meta" role="status" data-ops-awaiting="">{t("ops.review.waiting")}</p> : null}
      <p className="ops-sheet-actions">
        <Button size="sm" variant="secondary" onClick={onOpenSheet}>{t("ops.sheet.open")}</Button>
        {canRecord ? (
          <>
            <Button size="sm" variant="primary" disabled={!toSend.length || awaiting} onClick={() => onReview("sent")} title={toSend.length ? t("ops.sheet.record_sent_title", { count: toSend.length }) : t("ops.sheet.all_sent")}>{t("ops.sheet.review_sent")}</Button>
            <Button size="sm" variant="secondary" disabled={!toConfirm.length || awaiting} onClick={() => onReview("confirmed")} title={toConfirm.length ? t("ops.sheet.record_confirmed_title", { count: toConfirm.length }) : t("ops.sheet.none_to_confirm")}>{t("ops.sheet.review_confirmed")}</Button>
          </>
        ) : null}
      </p>
    </div>
  );
}

export function sheetRank(line: InstructionSheet["lines"][number]): number {
  if (line.mismatch?.over_tolerance) return 0;
  if (line.status === "to_send") return 1;
  if (line.status === "sent") return 2;
  return 3;
}

/**
 * The review before a record (review T3): every line with a box, ticked when it is not yet at the
 * status and not in mismatch; for a confirmation, the quantity per line (the instructed one,
 * editable); a warning where the cut-off has passed; one button; one batch write; per line what
 * happened, a retry of what was not recorded, and a revert of what was.
 */
export function ReviewRecord({ sheet, target, nowMs, t, words, canRecord, awaiting, onRecorded, onClose }: {
  sheet: InstructionSheet;
  target: "sent" | "confirmed";
  nowMs: number;
  t: Translate;
  words: CountdownWords;
  canRecord: boolean;
  awaiting: boolean;
  onRecorded: () => void;
  onClose: () => void;
}) {
  const initial = useMemo(() => reviewLines(sheet, target, nowMs), [sheet, target, nowMs]);
  const [checked, setChecked] = useState<Record<string, boolean>>(() => Object.fromEntries(initial.map((item) => [item.line.ref, item.checked])));
  const [quantities, setQuantities] = useState<Record<string, string>>(() => Object.fromEntries(initial.map((item) => [item.line.ref, String(item.quantity)])));
  const [phase, setPhase] = useState<"review" | "recording" | "done">("review");
  const [outcomes, setOutcomes] = useState<BatchLineOutcome[]>([]);
  const [reverted, setReverted] = useState<Record<string, string>>({});
  const [failed, setFailed] = useState<string | null>(null);
  const review: ReviewLine[] = initial.map((item) => ({ ...item, checked: Boolean(checked[item.line.ref]) && item.blocked === null, quantity: Number(quantities[item.line.ref] ?? item.quantity) }));
  const ticked = review.filter((item) => item.checked && item.blocked === null);
  const invalid = ticked.some((item) => !Number.isFinite(item.quantity) || item.quantity < 0);

  const run = async (items: BatchItem[]) => {
    setPhase("recording");
    setFailed(null);
    try {
      const response = await api.recordGasDayStatusBatch(items);
      setOutcomes((current) => mergeOutcomes(current, batchOutcome(sheet, items, response.data)));
    } catch (error) {
      // Nothing came back: every line of this write is reported as not answered, to retry.
      setFailed(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
      setOutcomes((current) => mergeOutcomes(current, batchOutcome(sheet, items, null)));
    } finally {
      setPhase("done");
      onRecorded();
    }
  };
  const lastItems = useRef<BatchItem[]>([]);
  const start = () => {
    const items = batchItems(sheet, target, review);
    lastItems.current = items;
    void run(items);
  };
  const retry = () => {
    const open = new Set(outcomes.filter((item) => item.outcome === "refused" || item.outcome === "not_answered").map((item) => item.ref));
    void run(lastItems.current.filter((item) => open.has(item.line_ref)));
  };
  const revert = async (outcome: BatchLineOutcome) => {
    try {
      await api.recordGasDayStatus({ gas_day: sheet.gasDay, line_ref: outcome.ref, step: outcome.step, status: outcome.before, quantity_mwh: null, note: `reverted from ${target} by hand` });
      setReverted((current) => ({ ...current, [outcome.ref]: outcome.before }));
      onRecorded();
    } catch (error) {
      setFailed(t("ops.sheet.record_failed", { reason: error instanceof Error ? error.message : String(error) }));
    }
  };
  const statusText = (status: string) => {
    const word = statusWord(status);
    return word ? t(`ops.word.${word}`) : status;
  };

  if (phase !== "review") {
    const counts = { recorded: outcomes.filter((item) => item.outcome === "recorded").length, unchanged: outcomes.filter((item) => item.outcome === "unchanged").length, failed: outcomes.filter((item) => item.outcome === "refused" || item.outcome === "not_answered").length };
    return (
      <div className="ops-review" data-ops-review={phase}>
        {phase === "recording" ? <p role="status" className="ops-review-progress">{t("ops.review.recording", { count: lastItems.current.length })}</p> : <p role="status" data-ops-review-summary="">{t("ops.review.summary", counts)}</p>}
        {failed ? <p className="nx-errline" role="alert">{failed}</p> : null}
        <ul className="ops-review-outcomes" data-ops-review-outcomes="">
          {outcomes.map((item) => (
            <li key={item.ref} data-outcome={item.outcome}>
              <span className="ops-sheet-what">
                <span>{item.label}</span>
                <span className="nx-meta">{item.hub}</span>
              </span>
              <span className={`ops-word ops-tone-${item.outcome === "recorded" || item.outcome === "unchanged" ? "ok" : "attn"}`}>
                {reverted[item.ref] ? (reverted[item.ref] === "to_send" ? t("ops.review.reverted_to_send") : t("ops.review.reverted", { status: statusText(reverted[item.ref]) })) : t(`ops.review.outcome.${item.outcome}`, { reason: item.message ?? "" })}
              </span>
              {item.outcome === "recorded" && !reverted[item.ref] ? <Button size="sm" variant="quiet" disabled={awaiting} onClick={() => void revert(item)}>{item.before === "to_send" ? t("ops.review.revert_to_send") : t("ops.review.revert", { status: statusText(item.before) })}</Button> : <span />}
            </li>
          ))}
        </ul>
        <p className="ops-sheet-actions">
          {counts.failed ? <Button size="sm" variant="primary" disabled={phase === "recording" || awaiting} onClick={retry}>{t("ops.review.retry", { count: counts.failed })}</Button> : null}
          <Button size="sm" variant="secondary" onClick={onClose}>{t("ops.review.done")}</Button>
        </p>
        {awaiting ? <p className="nx-meta" role="status">{t("ops.review.waiting")}</p> : null}
      </div>
    );
  }
  return (
    <div className="ops-review" data-ops-review="review">
      <ul className="ops-review-lines">
        {review.map((item) => {
          const { line } = item;
          const deadline = line.deadlineUtc ? Date.parse(line.deadlineUtc) : NaN;
          return (
            <li key={line.ref} data-blocked={item.blocked ?? undefined}>
              <label className="ops-review-check">
                <input type="checkbox" checked={item.checked} disabled={item.blocked !== null || !canRecord} onChange={(event) => setChecked((current) => ({ ...current, [line.ref]: event.target.checked }))} />
                <span className="ops-sheet-what">
                  <span>{sheetLineLabel(line, t)}{line.simulated ? <SimTag t={t} /> : null}</span>
                  <span className="nx-meta">{hubAndPoint(line.hub, line.point)} · {statusText(line.status)}</span>
                  {item.blocked ? <span className="ops-tone-attn">{t(`ops.review.blocked.${item.blocked}`, { status: statusText(line.status) })}</span> : null}
                  {item.cutoffPassed && item.blocked === null ? <span className="ops-tone-attn" data-ops-cutoff-passed="">{t("ops.review.cutoff_passed", { at: clockText(deadline, nowMs, hubZone(line.hub), words) })}</span> : null}
                </span>
              </label>
              {target === "confirmed" && item.blocked === null ? (
                <label className="ops-review-qty">
                  <span className="ds-visually-hidden">{t("ops.review.quantity_label", { unit: line.unit })}</span>
                  <input type="text" inputMode="decimal" value={quantities[line.ref] ?? ""} onChange={(event) => setQuantities((current) => ({ ...current, [line.ref]: event.target.value.replace(/,/g, "") }))} aria-label={t("ops.review.quantity_label", { unit: line.unit })} />
                  <span className="nx-meta">{line.unit}</span>
                </label>
              ) : (
                <span className="ops-num ops-qty">{quantityText(line.quantity.value, line.unit, false)} <span className="nx-meta">{line.unit}</span></span>
              )}
            </li>
          );
        })}
      </ul>
      <p className="ops-sheet-actions">
        <Button size="sm" variant="primary" disabled={!canRecord || !ticked.length || invalid || awaiting} onClick={start}>{ticked.length ? t(target === "sent" ? "ops.review.confirm_sent" : "ops.review.confirm_confirmed", { count: ticked.length }) : t("ops.review.none")}</Button>
        <Button size="sm" variant="quiet" onClick={onClose}>{t("ops.review.cancel")}</Button>
      </p>
      {awaiting ? <p className="nx-meta" role="status">{t("ops.review.waiting")}</p> : null}
    </div>
  );
}

export function mergeOutcomes(current: BatchLineOutcome[], next: BatchLineOutcome[]): BatchLineOutcome[] {
  const byRef = new Map(current.map((item) => [item.ref, item]));
  for (const item of next) {
    const known = byRef.get(item.ref);
    // A retry keeps what the line was before the first record (its revert target).
    byRef.set(item.ref, known ? { ...item, before: known.before } : item);
  }
  return [...byRef.values()];
}

/** A sheet line's name: a cargo's send-out and a slot's at one terminal are told apart (R14). */
export function sheetLineLabel(line: SheetLine, t: Translate): string {
  if (line.group !== "send_out") return line.label;
  return t(line.cargoId ? "ops.row.cargo_send_out" : "ops.row.slot_send_out", { terminal: line.label });
}

export function sheetWords(t: Translate, words: CountdownWords): SheetWords {
  return {
    lineLabel: (line) => sheetLineLabel(line, t),
    title: t("ops.sheet.doc_title_plain"),
    simulatedFirst: t("ops.sheet.doc.simulated_first"),
    product: t("ops.sheet.doc.product"),
    shipper: (books) => t("ops.sheet.doc.shipper", { shipper: books }),
    gasDay: (day) => t("ops.sheet.doc.gas_day", { day }),
    zones: (zones) => t("ops.sheet.doc.zones", { zones }),
    prepared: (at, by) => t("ops.sheet.doc.prepared", { at, by: by || "–" }),
    columns: {
      gasDay: t("ops.sheet.col.gas_day"),
      hub: t("ops.sheet.col.hub"),
      point: t("ops.sheet.col.point"),
      flow: t("ops.sheet.col.flow"),
      direction: t("ops.sheet.col.direction"),
      quantity: t("ops.sheet.col.quantity"),
      unit: t("ops.sheet.col.unit"),
      deadline: t("ops.sheet.col.deadline"),
      basis: t("ops.sheet.col.basis"),
      simulated: t("ops.sheet.col.simulated"),
      status: t("ops.sheet.col.status"),
    },
    noPoint: t("ops.sheet.no_point"),
    direction: (line) => t(line.group === "storage" ? (line.direction === "in" ? "ops.sheet.dir.withdraw" : "ops.sheet.dir.inject") : line.direction === "in" ? "ops.sheet.dir.in" : "ops.sheet.dir.out"),
    basisWord: (basis, line) => line?.outage
      ? t("ops.sheet.basis.less_outage", { contract: quantityText(line.outage.contract, line.unit, false), cut: quantityText(line.outage.cut, line.unit, false), asset: line.outage.asset })
      : t(`ops.sheet.basis.${basis}`, { defaultValue: basis }),
    dayText: (day) => localDayWithYear(day, i18n.language),
    timeText: (ms, hub) => localHubTime(ms, hub, i18n.language, words),
    statusWord: (status) => {
      const word = statusWord(status);
      return word ? t(`ops.word.${word}`) : status;
    },
    simulatedMark: t("ops.sheet.sim_mark"),
    total: (hub) => t("ops.sheet.total", { hub }),
    tradeLabel: (trade) => t("ops.sheet.trade_notice", { side: t(`ops.row.${trade.direction === "in" ? "bought" : "sold"}`), name: trade.name || t(`ops.row.venue.${trade.venue ?? "exchange"}`, { defaultValue: trade.venue ?? "" }), trades: t("ops.row.trades", { count: trade.trades }) }),
    tradeBasis: t("ops.sheet.trade_basis"),
    offSheetHead: t("ops.sheet.off_head"),
    offSheet: (line) => t(`ops.sheet.off.${line.reason}`, { label: line.label, owner: line.owner ?? "" }),
  };
}

export function SheetDocument({ sheet, t, nowMs, preparedBy }: { sheet: InstructionSheet; t: Translate; nowMs: number; preparedBy: string }) {
  const [withStatus, setWithStatus] = useState(false);
  // The sheet is fixed at the moment it is opened ("prepared 09:12 CET by …").
  const [preparedMs] = useState(nowMs);
  const countdownWords = useCountdownWords();
  const text = sheetTable(sheet, sheetWords(t, countdownWords), { preparedMs, preparedBy, shipper: null, withStatus });
  const lines = text.split("\n").map((line) => line.split("\t"));
  const headerIndex = lines.findIndex((row) => row.length > 3);
  const head = lines.slice(0, Math.max(0, headerIndex)).filter((row) => row.join("").trim());
  const columns = headerIndex >= 0 ? lines[headerIndex] : [];
  const offIndex = lines.findIndex((row, index) => index > headerIndex && row.length === 1 && row[0] === t("ops.sheet.off_head"));
  const body = lines.slice(headerIndex + 1, offIndex > 0 ? offIndex : undefined).filter((row) => row.join("").trim());
  const off = offIndex > 0 ? lines.slice(offIndex + 1).filter((row) => row.join("").trim()) : [];
  const quantityColumn = 5;
  // The gas day, the hub, the unit and the cut-off each read on one line (round 3, R1).
  const NOWRAP_COLUMNS = new Set([0, 1, 6, 7]);
  // The flow and its basis read as a phrase: the table scrolls sideways before they are
  // squeezed to a word a line (review round 4).
  const WIDE_COLUMNS = new Set([3, 8]);
  const download = () => {
    const blob = new Blob([text], { type: "text/tab-separated-values;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `instruction-sheet-${sheet.gasDay}.tsv`;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const copy = () => {
    void navigator.clipboard?.writeText(text).then(() => showToast(t("ops.sheet.copied")));
  };
  return (
    <div className="ops-sheet-doc" data-ops-sheet-doc="">
      {head.map((row, index) => <p key={index} className={index === 0 && sheet.simulated ? "ops-tone-attn ops-sheet-head" : "nx-meta ops-sheet-head"}>{row[0]}</p>)}
      <label className="ops-sheet-option">
        <input type="checkbox" checked={withStatus} onChange={(event) => setWithStatus(event.target.checked)} />
        <span>{t("ops.sheet.with_status")}</span>
      </label>
      {/* What is copied, shown as a table: the same rows and cells as the tab-separated text. */}
      <div className="ops-sheet-pre" tabIndex={0} role="region" aria-label={t("ops.sheet.doc_title_plain")}>
        <table className="ops-sheet-table">
          <thead>
            <tr>{columns.map((cell, index) => <th key={index} scope="col" className={index === quantityColumn ? "ops-num" : undefined}>{cell}</th>)}</tr>
          </thead>
          <tbody>
            {body.map((row, rowIndex) => (
              <tr key={rowIndex} data-ops-sheet-total={row[3]?.startsWith(t("ops.sheet.total", { hub: row[1] })) ? "true" : undefined}>{row.map((cell, index) => <td key={index} className={index === quantityColumn ? "ops-num ops-nowrap" : NOWRAP_COLUMNS.has(index) ? "ops-nowrap" : WIDE_COLUMNS.has(index) ? "ops-sheet-wide" : undefined}>{cell}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
      {off.length ? (
        <>
          <p className="ops-group-head">{t("ops.sheet.off_head")}</p>
          <ul className="ops-off-sheet" data-ops-off-sheet-list="">{off.map((row, index) => <li key={index}>{row.join(" · ")}</li>)}</ul>
        </>
      ) : null}
      <p className="ops-sheet-actions">
        <Button size="sm" variant="secondary" onClick={copy}>{t("ops.sheet.copy")}</Button>
        <Button size="sm" variant="secondary" onClick={download}>{t("ops.sheet.download")}</Button>
      </p>
      <p className="nx-meta">{t("ops.sheet.never_sends")}</p>
    </div>
  );
}

/** The line drawer's head actions: its storage plan, its contract in Nominations (an assessment). */
export function LineActions({ hub, row, data, t, onOpen }: { hub: OperationsHubDTO; row: OperationsRowDTO; data: OperationsTimelineDTO | undefined; t: Translate; onOpen: (target: OpsTarget) => void }) {
  if (row.group === "storage") return <Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "storage" })}>{t("ops.drawer.open_storage")}</Button>;
  if (!row.ref.startsWith("contract:")) return null;
  const tomorrow = data?.days.find((day) => day.which === "tomorrow")?.gas_day ?? data?.days[0]?.gas_day ?? "";
  const cell = row.days[tomorrow];
  // The Nominations assessment opens on this contract with the line's expected quantity (T16).
  const quantityMwh = cell ? Math.abs(cell.status?.expected?.mwh ?? cell.quantity.mwh) : null;
  return <Button size="sm" variant="quiet" onClick={() => onOpen({ kind: "nominations", contract: row.ref.slice("contract:".length), quantityMwh, gasDay: tomorrow })} title={hub.hub}>{t("ops.drawer.open_nominations")}</Button>;
}
