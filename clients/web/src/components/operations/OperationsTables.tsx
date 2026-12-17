/** The operations screen's tables: deadlines, flows, balance and capacity (see OperationsScreen.tsx). */

import { memo, useMemo, useState } from "react";
import {
  type OperationsCellDTO,
  type OperationsHubDTO,
  type OperationsRowDTO,
  type OperationsTimelineDTO,
} from "@/api/client";
import {
  balanceWord,
  bandInUnit,
  cellWord,
  filteredNet,
  filterRows,
  hubAndPoint,
  lineFigures,
  moneyText,
  ownerRows,
  provisionalDays,
  quantityText,
  rowCapacity,
  tradeRowParts,
  wordTone,
  type CapacityLine,
  type DeadlineLine,
  type SourceFilter,
} from "@/app/model/operationsModel";
import { formatMeasure } from "@/app/time/valueFormat";
import { countdown, type CountdownWords } from "@/components/ui/countdownModel";
import { Button, NoSource } from "@/components/ui";
import { useSimulatedPills } from "@/components/ui/SimulatedScope";
import { Translate, deskDay } from "./operationsShared";


/* ------------------------------------------------------------------ pieces */

export function ErrLine({ text, t, onRetry }: { text: string; t: Translate; onRetry: () => void }) {
  return (
    <p className="nx-errline" role="alert">
      <span>{text}</span>
      <Button size="sm" variant="quiet" onClick={onRetry}>{t("opp.retry")}</Button>
    </p>
  );
}

export function SimTag({ t }: { t: Translate }) {
  return (
    <span className="ds-cell-mark" data-state="simulated" title={t("ops.sim_long")}>
      <span aria-hidden="true">{t("board.sim")}</span>
      <span className="ds-visually-hidden">{t("ops.sim_long")}</span>
    </span>
  );
}

export function hubUnitWord(hub: OperationsHubDTO): string {
  return `${hub.hub} · ${hub.unit}`;
}

export function lineMeta(hub: OperationsHubDTO, row: OperationsRowDTO, t: Translate): string {
  // "TTF · TTF" is printed once (review 24).
  return [`${hubAndPoint(hub.hub, row.point)} · ${hub.unit}`, row.book ? t("ops.whose", { book: row.book }) : null, row.whose === "owner" ? t("ops.owner.short", { owner: row.owner ?? "" }) : null].filter(Boolean).join(" · ");
}

export function NextText({ line, nowMs, t, words }: { line: DeadlineLine; nowMs: number; t: Translate; words: CountdownWords }) {
  const figure = countdown(line.atMs, nowMs, line.timeZone, words);
  return (
    <span className={`ops-next-text nx-cd-${figure?.tone ?? "neutral"}`}>
      {t(`ops.deadline.${line.kind}`, { hub: line.hub, day: deskDay(line.gasDay), count: line.count })}
      {figure ? ` · ${t("ops.deadline.by", { at: figure.at })}` : ""}
      {figure?.left ? ` · ${words.inTime(figure.left)}` : ""}
    </span>
  );
}

export function DeadlineList({ lines, nowMs, t, words, limit, dim }: { lines: DeadlineLine[]; nowMs: number; t: Translate; words: CountdownWords; limit: number; dim: boolean }) {
  const coming = lines.filter((line) => !line.passed);
  const passed = lines.filter((line) => line.passed);
  const shownComing = coming.slice(0, limit);
  const shownPassed = passed.slice(0, Math.max(0, limit - shownComing.length));
  const more = coming.length - shownComing.length + passed.length - shownPassed.length;
  const item = (line: DeadlineLine) => {
    const figure = countdown(line.atMs, nowMs, line.timeZone, words);
    return (
      <li key={line.key} data-deadline-kind={line.kind} data-passed={line.passed ? "true" : undefined}>
        <span className="ops-dl-what">
          <span>{t(`ops.deadline.${line.kind}`, { hub: line.hub, day: deskDay(line.gasDay), count: line.count })}</span>
          {line.labels.length ? <span className="nx-meta" title={line.labels.join(", ")}>{line.labels.slice(0, 2).join(", ")}{line.labels.length > 2 ? ` ${t("ops.more", { count: line.labels.length - 2 })}` : ""}</span> : null}
        </span>
        <span className={`ops-dl-at nx-cd-${line.passed ? "neutral" : figure?.tone ?? "neutral"}`}>
          {/* A passed deadline names its zone too ("passed Thu 13:00 UK"), never a bare clock. */}
          <span>{line.passed ? (figure ? words.passed(figure.at) : "") : t("ops.deadline.by", { at: figure?.at ?? "" })}</span>
          {figure?.left ? <span className="nx-meta">{figure.left}</span> : null}
        </span>
      </li>
    );
  };
  return (
    <div className={dim ? "ops-dim" : undefined}>
      <ul className="ops-dl" data-ops-deadlines="">{shownComing.map(item)}</ul>
      {shownPassed.length ? (
        <>
          <p className="ops-group-head">{t("opp.group.passed")}</p>
          <ul className="ops-dl" data-ops-deadlines="passed">{shownPassed.map(item)}</ul>
        </>
      ) : null}
      {more > 0 ? <p className="nx-meta ops-more" data-more={more}>{t("ops.more", { count: more })}</p> : null}
    </div>
  );
}

export function dayHead(day: OperationsTimelineDTO["days"][number], t: Translate): string {
  return day.which === "today" ? t("ops.day.within") : day.which === "tomorrow" ? t("ops.day.ahead") : isWeekend(day.gas_day) ? t("ops.day.weekend") : "";
}

export function TableCols({ days }: { days: OperationsTimelineDTO["days"] }) {
  return (
    <colgroup>
      <col className="ops-col-flow" />
      <col className="ops-col-cap" />
      {days.map((day) => <col key={day.gas_day} className={day.which === "tomorrow" ? "ops-col-da" : undefined} />)}
    </colgroup>
  );
}

/** A cell's mismatch in words: both numbers, the difference, the tolerance (review T1). */
export function mismatchText(cell: OperationsCellDTO, unit: string, t: Translate): string | null {
  const figures = lineFigures(cell);
  if (!figures.overTolerance || figures.nominated === null) return null;
  return t("ops.mismatch.figures", {
    expected: quantityText(figures.expected, unit, false),
    nominated: quantityText(figures.nominated, unit, false),
    difference: quantityText(figures.difference, unit),
    pct: figures.pct === null ? "–" : Math.round(figures.pct * 10) / 10,
    tolerance: figures.tolerancePct,
    unit,
  });
}

/** The table's rows for the filter, each hub's group head, the owner's gas apart. Memoised: a
 *  clock tick does not redraw it (review 16). */
export const FlowsTable = memo(function FlowsTable({ data, days, filter, capacityDay, t, compact, onRow }: {
  data: OperationsTimelineDTO;
  days: OperationsTimelineDTO["days"];
  filter: SourceFilter;
  capacityDay: string | null;
  t: Translate;
  compact: boolean;
  onRow: (hub: OperationsHubDTO, row: OperationsRowDTO) => void;
}) {
  const pills = useSimulatedPills();
  const dayIds = useMemo(() => days.map((day) => day.gas_day), [days]);
  const trackedIds = useMemo(() => new Set(data.days.filter((day) => day.tracked).map((day) => day.gas_day)), [data]);
  const cellOf = (hub: OperationsHubDTO, row: OperationsRowDTO, day: OperationsTimelineDTO["days"][number]) => {
    const cell = row.days[day.gas_day];
    if (!cell) return <td key={day.gas_day} className="ops-num ops-cell" data-which={day.which}><span className="nx-quiet">–</span></td>;
    const word: ReturnType<typeof cellWord> = row.whose === "owner" ? "owner" : cellWord(cell, trackedIds.has(day.gas_day));
    const mismatch = mismatchText(cell, hub.unit, t);
    const figures = mismatch ? lineFigures(cell) : null;
    return (
      <td key={day.gas_day} className="ops-num ops-cell" data-which={day.which} data-word={word} data-mismatch={mismatch ? "true" : undefined} title={[statusTitle(cell, t), mismatch, mismatch ? t("ops.mismatch.next", { expected: quantityText(figures?.expected, hub.unit, false), nominated: quantityText(figures?.nominated, hub.unit, false) }) : null].filter(Boolean).join(" · ")}>
        <span className="ops-qty">
          {quantityText(cell.quantity.value, hub.unit)}
          {cell.simulated && pills ? <SimTag t={t} /> : null}
        </span>
        <span className={`ops-word ops-tone-${wordTone(word)}`}>{t(`ops.word.${word}`)}</span>
        {figures ? <span className="ops-word ops-tone-attn" data-ops-agent="">{t("ops.cell.agent", { quantity: quantityText(figures.nominated, hub.unit, false) })}</span> : null}
      </td>
    );
  };
  return (
    <table className="ops-table" data-ops-table="" data-density={compact ? "compact" : undefined}>
      <TableCols days={days} />
      <thead>
        <tr>
          <th scope="col">{t("ops.col.flow")}</th>
          <th scope="col" className="ops-num">{capacityDay ? t("ops.col.capacity", { day: deskDay(capacityDay) }) : t("ops.col.capacity_none")}</th>
          {days.map((day) => (
            <th key={day.gas_day} scope="col" className="ops-num" data-which={day.which}>
              <span>{deskDay(day.gas_day, true)}</span>
              <span className="ops-th-sub">{dayHead(day, t)}</span>
            </th>
          ))}
        </tr>
      </thead>
      {data.hubs.map((hub) => {
        const rows = filterRows(hub.rows, filter);
        const owners = ownerRows(hub.rows, filter);
        if (!rows.length && !owners.length && filter !== "all") return null;
        const delegated = hub.days.find((day) => day.gas_day === dayIds[0])?.delegated ?? [];
        return (
          <tbody key={hub.hub} data-ops-hub={hub.hub}>
            <tr className="ops-hub-head">
              <th scope="rowgroup" colSpan={2 + days.length}>{hubUnitWord(hub)}</th>
            </tr>
            {rows.map((row) => {
              const capacity = capacityDay ? rowCapacity(hub, row.key, capacityDay) : null;
              return (
                <tr key={row.key} className="ops-row" data-ops-row={row.group} data-cargo={row.cargo_id ?? undefined}>
                  <th scope="row">
                    <button type="button" className="ops-row-button" onClick={() => onRow(hub, row)} title={t("ops.row.open")}>
                      <span className="ops-row-label">{rowTitle(row, t)}</span>
                      <span className="ops-row-sub">{rowSub(row, t)}</span>
                    </button>
                  </th>
                  <td className="ops-num ops-cap">{capacity ? <CapacityCell capacity={capacity} unit={hub.unit} t={t} /> : <span className="nx-quiet" title={t("ops.capacity.none_title")}>–</span>}</td>
                  {days.map((day) => cellOf(hub, row, day))}
                </tr>
              );
            })}
            {filter !== "all" && rows.length ? (
              <tr className="ops-filtered-row" data-ops-filtered={hub.hub}>
                <th scope="row">{t("ops.filtered.row", { filter: t(`ops.filter.${filter}`) })}</th>
                <td />
                {days.map((day) => {
                  const net = filteredNet(hub, filter, day.gas_day);
                  return <td key={day.gas_day} className="ops-num" data-which={day.which}>{net ? quantityText(net.value, hub.unit) : <span className="nx-quiet">–</span>}</td>;
                })}
              </tr>
            ) : null}
            {delegated.length ? (
              <tr className="ops-delegated">
                <td colSpan={2 + days.length}>{delegated.map((item) => t("ops.delegated", { label: item.label, quantity: quantityText(item.quantity.value, hub.unit, false), unit: hub.unit, trader: item.trader_name || item.trader, day: deskDay(dayIds[0]) })).join(" · ")}</td>
              </tr>
            ) : null}
            {owners.length ? (
              <>
                <tr className="ops-owner-head" data-ops-owner-head={hub.hub}>
                  <th scope="rowgroup" colSpan={2 + days.length} title={t("ops.owner.title")}>
                    {owners[0].owner ? t("ops.owner.head", { owner: owners[0].owner }) : t("ops.owner.head_unknown")}
                  </th>
                </tr>
                {owners.map((row) => (
                  <tr key={row.key} className="ops-row ops-owner-row" data-ops-row="owner">
                    <th scope="row">
                      <button type="button" className="ops-row-button" onClick={() => onRow(hub, row)} title={t("ops.owner.title")}>
                        <span className="ops-row-label">{rowTitle(row, t)}</span>
                        <span className="ops-row-sub">{t("ops.owner.short", { owner: row.owner ?? "" })}</span>
                      </button>
                    </th>
                    <td className="ops-num ops-cap"><span className="nx-quiet">–</span></td>
                    {days.map((day) => cellOf(hub, row, day))}
                  </tr>
                ))}
              </>
            ) : null}
          </tbody>
        );
      })}
    </table>
  );
});

/** The cash-out row's label states its assumption (review T17). */
export function costLabel(hub: OperationsHubDTO, dayIds: readonly string[], t: Translate): string {
  const cost = hub.days.find((day) => dayIds.includes(day.gas_day) && day.cost_of_nothing && day.cost_of_nothing.basis !== "balanced" && day.cost_of_nothing.rate !== undefined && day.cost_of_nothing.rate !== null)?.cost_of_nothing;
  if (!cost) return t("ops.cost.extra_label");
  const rate = formatMeasure("price", cost.rate ?? null, { bare: true });
  if (cost.basis === "published") return t("ops.cost.extra_published", { rate, unit: cost.rate_unit });
  return t("ops.cost.extra_assumed", { rate, unit: cost.rate_unit });
}

/**
 * Each hub's balance per day, always in view: the net with what is still to buy or sell, and
 * under it the extra cost of leaving it to cash-out. With a filter on, it is the full balance,
 * labelled "all sources" (the filtered net is a row of the table). A provisional day shows its
 * net with its basis and its cost where the server could compute it (review 10, T18).
 */
export const BalanceTable = memo(function BalanceTable({ data, days, filter, t, compact, glance = false }: {
  data: OperationsTimelineDTO;
  days: OperationsTimelineDTO["days"];
  filter: SourceFilter;
  t: Translate;
  compact: boolean;
  glance?: boolean;
}) {
  const pills = useSimulatedPills();
  const dayIds = days.map((day) => day.gas_day);
  return (
    <table className={`ops-table ops-balance-table${glance ? " ops-glance" : ""}`} data-ops-glance={glance ? "" : undefined} data-density={compact ? "compact" : undefined}>
      {glance ? null : <TableCols days={days} />}
      <thead className={glance ? undefined : "ds-visually-hidden"}>
        <tr>
          <th scope="col">{t("ops.glance.hub")}</th>
          {glance ? null : <th scope="col" />}
          {days.map((day) => <th key={day.gas_day} scope="col" className="ops-num">{deskDay(day.gas_day, true)}{glance ? <span className="ops-th-sub">{dayHead(day, t)}</span> : null}</th>)}
        </tr>
      </thead>
      <tbody>
        {data.hubs.map((hub) => {
          const provisional = provisionalDays(hub, dayIds);
          return (
            <tr key={hub.hub} className="ops-balance-row" data-ops-balance={hub.hub}>
              <th scope="row">
                <span className="ops-row-label">{hubUnitWord(hub)}</span>
                <span className="ops-row-sub">{filter === "all" ? t("ops.balance.head") : t("ops.balance.all_sources")}</span>
                <span className="ops-row-sub" data-ops-cost-label="">{costLabel(hub, dayIds, t)}</span>
              </th>
              {glance ? null : <td />}
              {days.map((day) => {
                const summary = hub.days.find((item) => item.gas_day === day.gas_day);
                if (!summary) return <td key={day.gas_day} className="ops-num" data-which={day.which}><span className="nx-quiet">–</span></td>;
                const word = balanceWord(summary, provisional.has(day.gas_day));
                const band = bandInUnit(summary);
                const cost = summary.cost_of_nothing;
                const amount = quantityText(Math.abs(summary.net.value), hub.unit, false);
                const wordText = word === "to_sell" ? t("ops.balance.long", { quantity: amount }) : word === "to_buy" ? t("ops.balance.short", { quantity: amount }) : word === "provisional" ? t("ops.balance.provisional_word") : t("ops.balance.in_band");
                return (
                  <td key={day.gas_day} className="ops-num" data-which={day.which} data-balance={word} title={t(`ops.balance.title_${word}`, { band: band === null ? quantityText(summary.band?.mwh ?? null, "MWh/d", false) : quantityText(band, hub.unit, false), unit: band === null ? "MWh/d" : hub.unit })}>
                    <span className="ops-qty">
                      {word === "provisional" ? <span className="ops-provisional">({quantityText(summary.net.value, hub.unit)})</span> : <strong>{quantityText(summary.net.value, hub.unit)}</strong>}
                      {summary.simulated && pills ? <SimTag t={t} /> : null}
                    </span>
                    <span className={`ops-word ops-tone-${word === "to_sell" || word === "to_buy" ? "attn" : "neutral"}`}>{wordText}</span>
                    <span className="ops-word ops-cost" data-ops-cost={cost?.basis ?? "none"} title={cost ? costTitle(cost, t) + (word === "provisional" ? ` · ${t("ops.cost.provisional_title")}` : "") : undefined}>
                      {!cost ? (
                        <span className="nx-quiet">–</span>
                      ) : cost.basis === "balanced" ? (
                        t("ops.cost.cash_out", { money: moneyText(0, cost.currency ?? hub.currency) })
                      ) : cost.value === null ? (
                        <NoSource title={cost.reason ?? t("ops.cost.missing")}>{t("ops.cost.not_computed")}</NoSource>
                      ) : (
                        <>
                          {t("ops.cost.cash_out", { money: moneyText(cost.value, cost.currency) })}
                          {summary.simulated && pills ? <SimTag t={t} /> : null}
                        </>
                      )}
                    </span>
                  </td>
                );
              })}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
});

export function isWeekend(day: string): boolean {
  const date = new Date(`${day}T12:00:00Z`);
  return date.getUTCDay() === 0 || date.getUTCDay() === 6;
}

/** A trade row by its direction, its counterparty or venue, and its count (review 23). */
export function tradeTitle(row: OperationsRowDTO, t: Translate): string {
  const parts = tradeRowParts(row);
  const side = t(`ops.row.${parts.side}`);
  if (parts.name) return t("ops.row.trade_named", { side, name: parts.name });
  // Several trades: how many and with how many counterparties ("3 trades · 2 counterparties").
  const trades = parts.counterparties > 1 ? `${t("ops.row.trades", { count: parts.count })} · ${t("ops.row.counterparties", { count: parts.counterparties })}` : t("ops.row.trades", { count: parts.count });
  return t("ops.row.trade_count", { side, count: parts.count, trades });
}

export function rowTitle(row: OperationsRowDTO, t: Translate): string {
  switch (row.group) {
    case "entry":
      return row.point ? t("ops.row.entry", { point: row.point }) : row.label;
    case "send_out":
      // A cargo's plan and a slot's assumed rate at one terminal are two lines: say which.
      return t(row.cargo_id ? "ops.row.cargo_send_out" : "ops.row.slot_send_out", { terminal: row.label });
    case "storage":
      return t(row.direction === "in" ? "ops.row.withdrawal" : "ops.row.injection", { label: row.label });
    case "trades":
      return tradeTitle(row, t);
    default:
      return row.label;
  }
}

export function rowSub(row: OperationsRowDTO, t: Translate): string {
  const title = rowTitle(row, t);
  const parts = [
    row.group === "trades" ? (row.venue ? t(`ops.row.venue.${row.venue}`, { defaultValue: row.venue }) : null) : row.label !== title ? row.label : null,
    row.group === "trades" && !row.prompt_trade ? t("ops.row.trades", { count: tradeRowParts(row).count }) : null,
    row.book ? t("ops.whose", { book: row.book }) : null,
  ];
  return parts.filter(Boolean).join(" · ");
}

/**
 * What the expected quantity is, in words: with a status the contract quantity is the
 * expectation (T18); an outage's cut names the contract quantity, what the outage took and the
 * asset (review round 3, R2: "contract quantity" was written beside 21,058 when the contract
 * quantity is 81,891); a split line names the whole line the agent nominates.
 */
export function basisText(cell: OperationsCellDTO, t: Translate): string {
  const figures = lineFigures(cell);
  const unit = cell.quantity.unit;
  const parts = [figures.outage
    ? t("ops.basis.less_outage", { contract: quantityText(figures.outage.contract, unit, false), cut: quantityText(figures.outage.cut, unit, false), expected: quantityText(figures.expected, unit, false), unit, asset: figures.outage.asset })
    : t(cell.status && cell.basis === "contract_quantity" ? "ops.basis.contract_quantity_tracked" : `ops.basis.${figures.basis}`, { defaultValue: figures.basis })];
  if (figures.whole !== null) parts.push(t("ops.basis.whole_line", { whole: quantityText(figures.whole, unit, false), unit }));
  return parts.join(" · ");
}

export function statusTitle(cell: OperationsCellDTO, t: Translate): string {
  const status = cell.status;
  const parts = [basisText(cell, t)];
  if (status) {
    if (status.origin === "import") parts.push(status.by ? t("ops.status.by_agent_named", { by: status.by }) : t("ops.status.by_agent"));
    else if (status.origin === "manual" && status.by) parts.push(t("ops.status.by_hand", { by: status.by }));
  }
  for (const adjustment of cell.adjustments) parts.push(t("ops.status.outage", { asset: adjustment.asset, share: adjustment.share_out_pct }));
  return parts.join(" · ");
}

export function costTitle(cost: NonNullable<OperationsHubDTO["days"][number]["cost_of_nothing"]>, t: Translate): string {
  if (cost.basis === "published") return t("ops.cost.title_published", { day: deskDay(cost.published_gas_day ?? ""), publisher: cost.published_publisher ?? cost.published_source ?? "", rate: cost.rate, unit: cost.rate_unit });
  if (cost.basis === "assumption") return t("ops.cost.title_assumption", { set: cost.assumption_set ?? "", rate: cost.rate, unit: cost.rate_unit });
  return cost.reason ?? "";
}

/** Held against needed in the hub's unit; the booking's own unit on demand (review 21). */
export function CapacityCell({ capacity, unit, t }: { capacity: ReturnType<typeof rowCapacity> & object; unit: string; t: Translate }) {
  const { booking, needed, held, short } = capacity;
  const facility = booking.facility_name || booking.facility_id;
  if (!held) return <span title={t("ops.capacity.unit_title", { unit: booking.held.unit })}>{t("ops.capacity.held_only", { quantity: quantityText(booking.held.value, booking.held.unit, false), unit: booking.held.unit })}</span>;
  const isShort = (short?.value ?? 0) > 0.5;
  return (
    <span className={isShort ? "ops-tone-attn" : undefined} data-ops-capacity-cell="" title={t("ops.capacity.cell_title2", { facility, booked: quantityText(booking.held.value, booking.held.unit, false), bookedUnit: booking.held.unit, held: quantityText(held.value, unit, false), needed: quantityText(Math.abs(needed.value), unit, false), unit })}>
      {t("ops.capacity.cell", { held: quantityText(held.value, unit, false), needed: quantityText(Math.abs(needed.value), unit, false) })}
    </span>
  );
}

export function bookedText(line: CapacityLine): string {
  const booked = `${quantityText(line.booking.held.value, line.booking.held.unit, false)} ${line.booking.held.unit}`;
  // The booking in its own unit, with the hub unit's equivalent beside it (Easington kWh/d → th/d).
  if (line.held && line.held.unit !== line.booking.held.unit) return `${booked} (${quantityText(line.held.value, line.held.unit, false)} ${line.held.unit})`;
  return booked;
}

export function CapacityList({ lines, t, limit }: { lines: readonly CapacityLine[]; t: Translate; limit: number }) {
  // Whole rows only, the rest counted and opened on request (review round 3, R1).
  const [all, setAll] = useState(false);
  if (!lines.length) return <p className="nx-quiet">{t("ops.capacity.none_held")}</p>;
  const shown = all ? lines : lines.slice(0, limit);
  const more = lines.length - shown.length;
  return (
    <>
    <table className="ops-cap-table" data-ops-capacity="">
      <thead>
        <tr>
          <th scope="col">{t("ops.capacity.col.facility")}</th>
          <th scope="col">{t("ops.capacity.col.kind")}</th>
          <th scope="col" className="ops-num">{t("ops.capacity.col.held")}</th>
          <th scope="col" className="ops-num">{t("ops.capacity.col.needed")}</th>
          <th scope="col" className="ops-num">{t("ops.capacity.col.short")}</th>
        </tr>
      </thead>
      <tbody>
        {shown.map((line) => (
          <tr key={`${line.booking.booking_id}:${line.hub}`} data-ops-capacity-paired={line.paired ? "true" : "false"}>
            <th scope="row">
              <span>{line.booking.facility_name || line.booking.facility_id}</span>
              <span className="nx-meta"> · {line.paired ? `${line.hub} · ${line.rows.join(", ")}` : <span title={t("ops.capacity.unpaired_title")}>{t("ops.capacity.unpaired")}</span>}</span>
            </th>
            <td>{t(`ops.capacity.kind.${line.booking.facility_kind}`, { defaultValue: line.booking.facility_kind })}{line.booking.direction ? ` · ${t(`ops.capacity.kind.${line.booking.direction.toLowerCase()}`, { defaultValue: line.booking.direction.toLowerCase() })}` : ""}</td>
            <td className="ops-num">{bookedText(line)}</td>
            <td className="ops-num">{line.needed ? `${quantityText(Math.abs(line.needed.value), line.unit, false)} ${line.unit}` : "–"}</td>
            <td className="ops-num">{!line.short ? "–" : line.short.value > 0.5 ? <span className="ops-tone-attn">{quantityText(line.short.value, line.unit, false)} {line.unit}</span> : t("ops.capacity.covered")}</td>
          </tr>
        ))}
      </tbody>
    </table>
    {more > 0 ? <p className="ops-more-line"><Button size="sm" variant="quiet" data-more={more} onClick={() => setAll(true)}>{t("ops.more", { count: more })}</Button></p> : null}
    </>
  );
}

/** Copy for Excel: one row per flow and balance, units in the header, each hub in its own unit;
 *  a simulated figure is marked in its own column. */
export function flowsTable(data: OperationsTimelineDTO | undefined, dayIds: readonly string[], filter: SourceFilter, t: Translate) {
  const headers = [t("ops.col.hub"), t("ops.col.unit"), t("ops.col.flow"), ...dayIds.map((day) => deskDay(day, true)), t("ops.sheet.col.simulated")];
  const rows: (string | number | null)[][] = [];
  for (const hub of data?.hubs ?? []) {
    for (const row of filterRows(hub.rows, filter)) {
      const simulated = dayIds.some((day) => row.days[day]?.simulated);
      rows.push([hub.hub, hub.unit, rowTitle(row, t), ...dayIds.map((day) => row.days[day]?.quantity.value ?? null), simulated ? t("ops.sheet.sim_mark") : ""]);
    }
    for (const row of ownerRows(hub.rows, filter)) {
      rows.push([hub.hub, hub.unit, `${rowTitle(row, t)} (${t("ops.owner.short", { owner: row.owner ?? "" })})`, ...dayIds.map((day) => row.days[day]?.quantity.value ?? null), dayIds.some((day) => row.days[day]?.simulated) ? t("ops.sheet.sim_mark") : ""]);
    }
    const balanceSim = dayIds.some((day) => hub.days.find((item) => item.gas_day === day)?.simulated);
    rows.push([hub.hub, hub.unit, filter === "all" ? t("ops.balance.head") : t("ops.balance.all_sources"), ...dayIds.map((day) => hub.days.find((item) => item.gas_day === day)?.net.value ?? null), balanceSim ? t("ops.sheet.sim_mark") : ""]);
    rows.push([hub.hub, hub.days[0]?.cost_of_nothing?.currency ?? hub.currency, costLabel(hub, dayIds, t), ...dayIds.map((day) => hub.days.find((item) => item.gas_day === day)?.cost_of_nothing?.value ?? null), balanceSim ? t("ops.sheet.sim_mark") : ""]);
  }
  return { headers, rows, preamble: [t("ops.flows.title"), t("ops.flows.meta")] };
}
