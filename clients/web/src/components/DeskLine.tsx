/**
 * The desk line under the top bar (design amendment 4), in every area: P&L today (an estimate),
 * the largest mandate use or a breach, and the selected contract's net position. Each figure
 * opens where it is worked on (Book). Reads Today's shared read and the position ladder's (the
 * same cached reads the board makes; no request of its own beyond them).
 *
 * A figure moved by a simulated mark carries the sim tag (rule 17, review item 3); the selected
 * contract's nets are read live, and "flat" is not "no deals" (review item 8).
 */
import { useEffect, useMemo, useState } from "react";

import { api } from "@/api/client";
import { readKey, useCachedRead } from "@/app/data/readCache";
import { useDeskToday } from "@/app/hooks/useDeskToday";
import { useNow } from "@/app/data/connection";
import { deskLimitParts, deskLine, deskReadState, selectionNets, type DeskLine as DeskLineData, type DeskLineFigure, type DeskReadState } from "@/app/model/deskLineModel";
import { breachText } from "@/app/model/limitBreaches";
import { quoteAge, countdownWords } from "@/components/ui/countdownModel";
import { BOARD_HUBS, boardContracts, gasDayOf, positionOnBoard } from "@/app/model/traderBoardModel";
import { formatMeasure } from "@/app/time/valueFormat";
import { ValueMark } from "@/components/ui";
import { useDeskSelection } from "@/stores/deskSelection";
import { useApiStore } from "@/stores/api";

type Translate = (key: string, options?: Record<string, unknown>) => string;

function figureText(figure: DeskLineFigure, kind: "money" | "volume" | "pct"): string {
  if (figure.value === null || figure.value === undefined) return "–";
  if (kind === "pct") return `${Math.round(figure.value)}%`;
  return formatMeasure(kind === "money" ? "pnl" : "volume", figure.value, { signed: true, decimals: 0, unit: figure.unit ?? null });
}

function SimTag({ t }: { t: Translate }) {
  return (
    <span className="ds-cell-mark desk-line-sim" data-state="simulated" title={t("board.sim_long")}>
      <span aria-hidden="true">{t("board.sim")}</span>
      <span className="ds-visually-hidden">{t("board.sim_long")}</span>
    </span>
  );
}

/**
 * The last desk line read in this tab, kept so a re-read (a new gas day, a reconnect) shows the
 * last known figures with their age instead of an empty sentence (review round 3, A3).
 */
let kept: { line: DeskLineData; atMs: number; principal: string } | null = null;

/** What a figure says while its read has not answered: never the empty-state sentence. */
function ReadNote({ state, t, nowMs }: { state: DeskReadState; t: Translate; nowMs: number }) {
  if (state.kind === "unavailable") {
    const reason = state.reason === "timeout" ? t("deskline.reason.timeout") : t("deskline.reason.error");
    return <span className="nx-nosrc" title={state.detail ?? undefined}>{t("deskline.not_available", { reason })}</span>;
  }
  if (state.kind === "kept") return <span className="nx-quiet">{t("deskline.kept_age", { age: quoteAge(new Date(state.atMs).toISOString(), nowMs, countdownWords(t)) })}</span>;
  return <span className="nx-quiet">{t("board.reading")}</span>;
}

/** When the read now waiting started waiting (ms epoch), null while it is not waiting. */
function useWaitingSince(waiting: boolean): number | null {
  const [since, setSince] = useState<number | null>(() => (waiting ? Date.now() : null));
  useEffect(() => {
    setSince((current) => (waiting ? current ?? Date.now() : null));
  }, [waiting]);
  return since;
}

function errorText(error: unknown): string | null {
  if (!error) return null;
  return error instanceof Error ? error.message : String(error);
}

/** What the limit is and what it is valued at, in words: "credit line, at settlement". */
function limitBasisText(limitKind: string | undefined, valuedAt: string | null | undefined, t: (key: string, options?: Record<string, unknown>) => string): string {
  const kind = t(`strip.limit_kind.${limitKind ?? "limit"}`, { defaultValue: (limitKind ?? "limit").replace(/_/g, " ") });
  return valuedAt ? t("deskline.limit_valued", { kind, valued_at: t(`strip.valued_at.${valuedAt}`, { defaultValue: valuedAt }) }) : kind;
}

export function DeskLine({ t, enabled, onOpenBook }: { t: Translate; enabled: boolean; onOpenBook: (task: "position" | "limits") => void }) {
  const desk = useDeskToday(enabled);
  const selectedKey = useDeskSelection((state) => state.contractKey);
  // With no contract chosen the line shows the front month (M1), per hub from the same ladder.
  const contractKey = selectedKey ?? "M1";
  const ladder = useCachedRead(enabled ? readKey("/portfolio/position-ladder", { months: 15 }) : null, (signal) => api.positionLadder(15, { signal }).then((r) => r.data));
  const gasDay = gasDayOf(Date.now());
  const contracts = useMemo(() => boardContracts(gasDay), [gasDay]);
  const chosen = useMemo(() => {
    const contract = contracts.find((item) => item.key === contractKey) ?? null;
    const rows = ladder.data?.rows ?? null;
    return selectionNets(contract, rows ? positionOnBoard(rows, contracts, BOARD_HUBS) : null, rows ? rows.length : null, BOARD_HUBS);
  }, [contracts, contractKey, ladder.data]);
  const nowMs = useNow(5_000);
  const principal = useApiStore((state) => state.currentUser?.principal_id ?? null);
  const waiting = !desk.today && !desk.error;
  const waitingSince = useWaitingSince(waiting);
  const ladderWaiting = !ladder.data && !ladder.error;
  const ladderSince = useWaitingSince(ladderWaiting);
  const line = deskLine(desk.today, chosen ? { contract: chosen.contract, nets: chosen.nets, selected: Boolean(selectedKey) } : null);
  useEffect(() => {
    if (desk.today && principal) kept = { line, atMs: Date.now(), principal };
  });
  // Another caller never sees the figures kept for the last one.
  const keptHere = kept && kept.principal === principal ? kept : null;
  const read = deskReadState({
    hasData: Boolean(desk.today),
    loading: waiting,
    error: desk.error,
    loadingSinceMs: waitingSince,
    keptAtMs: !desk.today && keptHere ? keptHere.atMs : null,
    nowMs,
  });
  const ladderRead = deskReadState({ hasData: Boolean(ladder.data), loading: ladderWaiting, error: errorText(ladder.error), loadingSinceMs: ladderSince, keptAtMs: null, nowMs });
  if (!enabled) return null;
  // Before the read answers, a kept line stands in with its age; never "no deals" while reading.
  const shown = read.kind === "kept" && keptHere ? { ...keptHere.line, position: line.position } : line;
  const limitLabel = shown.mandate
    ? shown.mandate.breach
      ? t(shown.mandate.kind === "credit" ? "deskline.credit_breach" : "deskline.breach")
      : t(shown.mandate.kind === "credit" ? "deskline.credit" : "deskline.mandate")
    : t("deskline.limit");
  // Label, name, percentage and reason all of one limit (audit EN-15).
  const limitParts = deskLimitParts(shown.mandate);
  const limitReason = limitParts.reason
    ? limitParts.reason.kind === "expired"
      ? t("deskline.limit_expired")
      : breachText(limitParts.reason.note, t)
    : null;
  const limitCount = limitParts.count ? t(limitParts.count.key, { count: limitParts.count.count }) : null;
  return (
    <div className="desk-line" role="region" aria-label={t("deskline.label")} data-desk-line>
      <button type="button" className="desk-line-item" data-desk-line-item="pnl" onClick={() => onOpenBook("position")}>
        <span className="desk-line-name">{t("deskline.pnl")}</span>
        {read.kind === "reading" || read.kind === "unavailable" ? (
          <ReadNote state={read} t={t} nowMs={nowMs} />
        ) : shown.pnl.length === 0 ? (
          read.kind === "kept" ? <ReadNote state={read} t={t} nowMs={nowMs} /> : <span className="nx-nosrc">{t("deskline.no_deals")}</span>
        ) : (
          shown.pnl.map((figure) => (
            <span key={figure.unit ?? ""} className="desk-line-value num" data-stale={figure.stale ? "true" : undefined} data-simulated={figure.simulated ? "true" : undefined}>
              {figureText(figure, "money")}
              <ValueMark kind={figure.stale ? "stale" : "estimate"} />
              {figure.simulated ? <SimTag t={t} /> : null}
            </span>
          ))
        )}
        {read.kind === "kept" && shown.pnl.length > 0 ? <ReadNote state={read} t={t} nowMs={nowMs} /> : null}
      </button>
      <button type="button" className="desk-line-item" data-desk-line-item="mandate" data-limit-kind={shown.mandate?.kind} data-breach={shown.mandate?.breach ? "true" : undefined} title={shown.mandate ? [limitLabel, limitParts.pct === null ? null : figureText(shown.mandate, "pct"), shown.mandate.name, limitReason, limitBasisText(shown.mandate.limitKind, shown.mandate.valuedAt, t), limitCount].filter(Boolean).join(" · ") : undefined} onClick={() => onOpenBook("limits")}>
        <span className="desk-line-name">{limitLabel}</span>
        {shown.mandate ? (
          <span className="desk-line-value" data-simulated={shown.mandate.simulated ? "true" : undefined}>
            {limitParts.pct === null ? null : <><span className="num">{figureText(shown.mandate, "pct")}</span> </>}
            <span className="nx-quiet">{shown.mandate.name}</span>
            {limitReason ? <span className="nx-quiet" data-limit-reason> · {limitReason}</span> : null}
            <span className="nx-quiet" data-limit-basis={shown.mandate.limitKind}> · {limitBasisText(shown.mandate.limitKind, shown.mandate.valuedAt, t)}</span>
            {limitCount ? <span className="nx-quiet" data-limit-count> · {limitCount}</span> : null}
            {shown.mandate.simulated ? <SimTag t={t} /> : null}
          </span>
        ) : read.kind === "ready" ? (
          <span className="nx-nosrc">{t("deskline.no_limit")}</span>
        ) : (
          <ReadNote state={read} t={t} nowMs={nowMs} />
        )}
      </button>
      <button type="button" className="desk-line-item" data-desk-line-item="position" data-position-state={chosen?.state} onClick={() => onOpenBook("position")}>
        <span className="desk-line-name">
          {line.position
            ? line.position.selected
              ? t("deskline.position_selected", { contract: line.position.contract })
              : t("deskline.position_front", { contract: line.position.contract })
            : t("deskline.position")}
        </span>
        {chosen ? (
          chosen.state === "reading" ? (
            <ReadNote state={ladderRead.kind === "ready" ? { kind: "reading" } : ladderRead} t={t} nowMs={nowMs} />
          ) : chosen.state === "no_deals" ? (
            <span className="nx-nosrc">{t("deskline.no_deals")}</span>
          ) : chosen.state === "flat" ? (
            <span className="desk-line-value">{t("deskline.flat")}</span>
          ) : (
            <span className="desk-line-value num">
              {/* A hub with no position is left out (the line holds the hubs that hold one). */}
              {chosen.nets.filter((item) => item.net !== null && item.net !== 0).map((item, index) => (
                <span key={item.hub}>
                  {index > 0 ? " · " : ""}
                  {item.hub} {figureText({ value: item.net, unit: item.unit }, "volume")}
                </span>
              ))}
            </span>
          )
        ) : (
          <span className="nx-nosrc">{t("opp.position.none")}</span>
        )}
      </button>
    </div>
  );
}
