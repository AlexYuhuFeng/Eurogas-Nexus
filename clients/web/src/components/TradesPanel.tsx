import { useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, saveTextFile, type DealBlotterDTO, type DealRowDTO } from "@/api/client";
import type { AssignTradeInput, DealProblemDTO, ManualDealInput } from "@/api/deals";
import { readKey, useCachedRead } from "@/app/data/readCache";
import { DEAL_LIVE_MS, DEAL_TOPICS, useLiveTopics } from "@/app/hooks/useLive";
import {
  canAssign,
  canMakeTicket,
  canMakeTicketAgain,
  dealSourceText,
  decisionText,
  decisionValue,
  differingKeys,
  duplicateTrades,
  etrmColumn,
  feedState,
  importNoteLines,
  parseDecisionValue,
  positionKindText,
  sameTradeTwice,
  shownDecimal,
  ticketableKeys,
  todayIso,
} from "@/app/model/dealCaptureModel";
import { Button, DataGrid, Field, FileDrop, Instant, PanelHeader, PeriodPicker, Select, Skeleton, StatusBadge, type DataGridColumn } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

// A phone trade, recorded once in the ETRM's own fields (D44).
const EMPTY_PHONE: ManualDealInput = {
  book: "",
  source: "phone",
  counterparty: "",
  trader: "",
  call_reference: "",
  hub: "",
  product: "",
  side: "buy",
  volume: "",
  volume_unit: "MWh/d",
  price: "",
  price_unit: "EUR/MWh",
  physical: true,
  instrument: "forward",
};

/**
 * Book → Trades (D44, slice 3): every trade of the day the moment it is done, so
 * Position, Limits and the board work on the live book while the ETRM stays the one record.
 * Screen trades arrive from the venues' trade feeds (the header says honestly that none is
 * connected yet) and from export files; a phone trade is recorded once here, with the decision
 * behind it, and makes its ETRM ticket. Each row has its trader and book (assigned here until the
 * ETRM books it), the decision behind it, and one ETRM column: Provisional, Ticket in file,
 * Booked (the ETRM's reference) or Differs (settled on Close the business day, which this page
 * links to and does not repeat). A trade that looks the same as another is shown as the same
 * trade twice until a trader keeps them apart or cancels the phone record. No price or position
 * figure is shown here: Position and Limits own them. Nothing here places an order or writes to
 * the ETRM.
 */
export function TradesPanel({ t, canWrite, onOpenClose }: { t: Translate; canWrite: boolean; onOpenClose: () => void }) {
  const { i18n } = useTranslation();
  const language = i18n.language;
  const [day, setDay] = useState(todayIso);
  const [trader, setTrader] = useState("");
  const [hub, setHub] = useState("");
  const [venue, setVenue] = useState("");
  const [book, setBook] = useState("");
  const [format, setFormat] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [manual, setManual] = useState<ManualDealInput>(EMPTY_PHONE);
  const [phoneTime, setPhoneTime] = useState("");
  const [phoneDecision, setPhoneDecision] = useState("");
  const [duplicates, setDuplicates] = useState<DealRowDTO[] | null>(null);
  const [history, setHistory] = useState<DealRowDTO[] | null>(null);
  const [resolving, setResolving] = useState<{ id: string; note: string } | null>(null);
  const [assigning, setAssigning] = useState<{ row: DealRowDTO; trader: string; book: string } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const filters = { day, trader, hub, venue };
  const read = useCachedRead(readKey("/desk/deals", filters), (signal) =>
    api.dealBlotter(filters, { signal }).then((response) => response.data),
  );
  const formats = useCachedRead(readKey("/desk/deals/formats"), (signal) =>
    api.dealFormats({ signal }).then((response) => response.data),
  );
  // The open differences live on Close; here only which trades differ (the ETRM column).
  const bookings = useCachedRead(readKey("/desk/deals/etrm-bookings", { day }), (signal) =>
    api.etrmBookings(day, { signal }).then((response) => response.data),
  );
  const refresh = () => {
    read.refresh();
    bookings.refresh();
  };
  // Another trader's import, a phone trade, a correction or a booking read shows here at once.
  useLiveTopics(DEAL_TOPICS, refresh, { minIntervalMs: DEAL_LIVE_MS });
  const data: DealBlotterDTO | undefined = read.data;
  const chosenBook = book || data?.books[0]?.book_id || "";
  const differing = useMemo(() => differingKeys(bookings.data?.differences), [bookings.data]);
  const bookName = useMemo(() => new Map((data?.books ?? []).map((item) => [item.book_id, item.name])), [data]);
  const refOf = useMemo(() => new Map((data?.deals ?? []).map((row) => [row.deal_key, `${row.venue} ${row.venue_trade_id}`])), [data]);
  const decisions = useMemo(() => data?.choices.decisions ?? [], [data]);
  const bookOptions = (data?.books ?? []).map((item) => ({ value: item.book_id, label: item.name }));

  const fail = (caught: unknown) => setMessage(caught instanceof Error ? caught.message : String(caught));

  const importFile = (file: File | undefined) => {
    if (!file || !chosenBook) return;
    setBusy(true);
    setMessage(null);
    api
      .importDeals(file, chosenBook, format || undefined)
      .then((response) => {
        const result = response.data;
        setMessage([t("deals.imported", { file: file.name, format: result.format_title, ...result.counts }), ...importNoteLines(result, t)].join(" "));
        refresh();
      })
      .catch(fail)
      .finally(() => {
        setBusy(false);
        if (fileRef.current) fileRef.current.value = "";
      });
  };

  // Record a phone trade once, then link the decision behind it. A possible duplicate of the day
  // comes back as a warning (the same trade twice?): the trader keeps both or does not record it.
  const savePhone = (keepBoth = false) => {
    setBusy(true);
    setMessage(null);
    const when = phoneTime ? { trade_time: new Date(phoneTime).toISOString() } : day !== todayIso() ? { trade_date: day } : {};
    const decision = parseDecisionValue(phoneDecision);
    api
      .enterManualDeal({
        ...manual,
        ...when,
        source: "phone",
        book: manual.book || chosenBook,
        trader: manual.trader?.trim() || undefined,
        call_reference: manual.call_reference?.trim() || undefined,
        keep_both: keepBoth || undefined,
      })
      .then(async (response) => {
        const key = response.data.deal_key;
        setDuplicates(null);
        setManual({ ...EMPTY_PHONE, book: manual.book });
        setPhoneTime("");
        setPhoneDecision("");
        if (decision) await api.assignTrade({ deal_key: key, decision_kind: decision.kind, decision_ref: decision.ref });
        setMessage(t("deals.phone_saved", { key }));
        refresh();
      })
      .catch((caught) => {
        const found = duplicateTrades(caught);
        if (found) setDuplicates(found);
        else fail(caught);
      })
      .finally(() => setBusy(false));
  };

  // The ETRM ticket (etrm.ticket.v1) is saved as a file; each trade then reads "Ticket in file".
  const makeTicket = (keys: string[], again = false) => {
    if (!keys.length) return;
    setBusy(true);
    setMessage(null);
    api
      .makeEtrmTicket(keys, again)
      .then((response) => {
        const ticket = response.data;
        if (ticket.content && ticket.file_name) saveTextFile(ticket.content, ticket.file_name, ticket.media_type ?? undefined);
        setMessage(t("deals.ticket_saved", { file: ticket.file_name ?? ticket.reference }));
        refresh();
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  // Trader and book (before the ETRM books it), the decision behind it, or look-alikes kept apart.
  const assign = (body: AssignTradeInput, done: (ref: string, ticketAgain: boolean) => string) => {
    setBusy(true);
    setMessage(null);
    api
      .assignTrade(body)
      .then((response) => {
        setAssigning(null);
        setMessage(done(refOf.get(body.deal_key) ?? body.deal_key, response.data.ticket_made_before));
        refresh();
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const saveAssignment = () => {
    if (!assigning) return;
    const { row } = assigning;
    const nextTrader = assigning.trader.trim();
    assign(
      {
        deal_key: row.deal_key,
        trader: nextTrader && nextTrader !== row.trader ? nextTrader : undefined,
        book: assigning.book && assigning.book !== row.book_id ? assigning.book : undefined,
      },
      (ref, ticketAgain) => t(ticketAgain ? "trades.assigned_ticket_again" : "trades.assigned", { ref }),
    );
  };

  const linkDecision = (row: DealRowDTO, value: string) => {
    const chosen = parseDecisionValue(value);
    assign(
      chosen ? { deal_key: row.deal_key, decision_kind: chosen.kind, decision_ref: chosen.ref } : { deal_key: row.deal_key, clear_decision: true },
      (ref) => t("trades.decision_saved", { ref }),
    );
  };

  const keepApart = (row: DealRowDTO) =>
    assign({ deal_key: row.deal_key, keep_apart_from: row.same_as ?? [] }, () => t("trades.kept_apart"));

  // The same trade twice: the phone record goes, the trade from the feed or the file stays.
  const cancelRecord = (row: DealRowDTO) => {
    setBusy(true);
    setMessage(null);
    api
      .enterManualDeal({ book: row.book_id ?? chosenBook, deal_key: row.deal_key, status: "cancelled" })
      .then(() => {
        setMessage(t("trades.record_cancelled", { ref: refOf.get(row.deal_key) ?? row.deal_key }));
        refresh();
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  // Physical or financial by hand (recorded as entered by hand); "" gives it back to the rule.
  const setKind = (row: DealRowDTO, kind: string) => {
    api
      .setDealPositionKind(row.deal_key, kind === "physical" || kind === "financial" ? kind : null)
      .then(() => read.refresh())
      .catch(fail);
  };

  const resolve = (problem: DealProblemDTO, note: string) => {
    if (note.trim().length < 3) return;
    api
      .resolveDealProblem(problem.problem_id, note.trim())
      .then(() => {
        setResolving(null);
        read.refresh();
      })
      .catch(fail);
  };

  const decisionOptions = useMemo(
    () => [
      { value: "", label: t("trades.decision.none") },
      ...decisions.map((item) => ({ value: decisionValue(item), label: t(`trades.decision.${item.kind}`, { name: item.label }) })),
    ],
    [decisions, t],
  );

  const columns: DataGridColumn<DealRowDTO>[] = [
    {
      id: "time",
      header: t("deals.col.time"),
      value: (row) => row.trade_time_utc ?? "",
      render: (row) => <Instant value={row.trade_time_utc} />,
      sortable: true,
      priority: "secondary",
    },
    { id: "hub", header: t("deals.col.hub"), value: (row) => row.hub, sortable: true, rowHeader: true },
    { id: "period", header: t("deals.col.period"), value: (row) => row.product, cellTitle: (row) => `${row.delivery_start} – ${row.delivery_end}` },
    {
      id: "side",
      header: t("deals.col.side"),
      value: (row) => row.side,
      render: (row) => <span data-deal-side={row.side}>{t(`deals.side.${row.side}`)}</span>,
    },
    {
      // The trade's own size, to recognise it; totals and prices are Position's and Limits'.
      id: "volume",
      header: t("deals.col.volume"),
      type: "number",
      value: (row) => Number(row.volume),
      render: (row) => (
        <span>
          {shownDecimal(row.volume, language, 0)} <small className="ds-grid-unit">{row.volume_unit}</small>
        </span>
      ),
    },
    {
      id: "trader_book",
      header: t("trades.col.trader_book"),
      value: (row) => `${row.trader} ${row.book_id ?? ""}`,
      sortable: true,
      render: (row) => (
        <span data-trade-assigned={(row.assigned ?? []).join(" ") || undefined}>
          <span title={(row.assigned ?? []).length ? t("trades.assigned_hint") : undefined}>
            {row.trader} · {bookName.get(row.book_id ?? "") ?? row.book_id ?? "–"}
          </span>
          {canWrite && canAssign(row) && (
            <button type="button" className="link-button" data-trade-assign={row.deal_key} onClick={() => setAssigning({ row, trader: row.trader, book: row.book_id ?? "" })}>
              {" "}{t("trades.assign")}
            </button>
          )}
        </span>
      ),
      cellTitle: (row) => (row.status === "live" && !canAssign(row) ? t("trades.booked_assign_hint") : undefined),
    },
    {
      id: "counterparty",
      header: t("deals.col.counterparty"),
      value: (row) => row.counterparty ?? row.venue,
      render: (row) => (
        <>
          {row.cleared ? t("deals.cleared", { venue: row.venue }) : row.counterparty ?? "–"}
          {row.instrument === "option" && <span className="limit-badge" data-status="breach"> {t("deals.option")}</span>}
        </>
      ),
      priority: "secondary",
    },
    {
      id: "ref",
      header: t("deals.col.ref"),
      value: (row) => row.deal_key,
      render: (row) => (
        <>
          <span title={row.deal_key}>{row.venue} {row.venue_trade_id}</span>
          {row.versions > 1 && (
            <button type="button" className="link-button" data-deal-history={row.deal_key} onClick={() => api.dealHistory(row.deal_key).then((response) => setHistory(response.data)).catch(fail)}>
              {" "}{t("deals.versions", { count: row.versions })}
            </button>
          )}
          {row.status === "cancelled" && <span className="limit-badge" data-status="watch"> {t("deals.cancelled")}</span>}
          {sameTradeTwice(row) && (
            <span data-trade-same-twice={row.deal_key}>
              {" "}
              <span className="limit-badge" data-status="watch" title={t("trades.same_twice_hint", { refs: (row.same_as ?? []).map((key) => refOf.get(key) ?? key).join(", ") })}>
                {t("trades.same_twice")}
              </span>
              {canWrite && (
                <>
                  <button type="button" className="link-button" disabled={busy} data-trade-keep-apart={row.deal_key} onClick={() => keepApart(row)}>
                    {" "}{t("trades.keep_apart")}
                  </button>
                  {(row.origin === "phone" || row.origin === "manual") && (
                    <button type="button" className="link-button" disabled={busy} data-trade-cancel-record={row.deal_key} onClick={() => cancelRecord(row)}>
                      {" "}{t("trades.cancel_record")}
                    </button>
                  )}
                </>
              )}
            </span>
          )}
        </>
      ),
      priority: "secondary",
    },
    {
      id: "etrm",
      header: t("trades.col.etrm"),
      value: (row) => etrmColumn(row, differing) ?? "",
      render: (row) => {
        const state = etrmColumn(row, differing);
        if (state === null) return null;
        return (
          <span data-etrm-state={state}>
            {state === "provisional" && <span className="limit-badge" data-provisional="true" title={t("deals.provisional_hint")}>{t("trades.etrm.provisional")}</span>}
            {state === "ticket_made" && (
              <span className="limit-badge" data-provisional="true" data-etrm-ticket="made" title={t("deals.ticket_made_hint", { file: row.ticket_file_name ?? "", who: row.ticket_made_by ?? "" })}>
                <Instant value={row.ticket_made_at_utc} prefix={t("trades.etrm.ticket_made")} />
              </span>
            )}
            {state === "booked" && <span title={row.booked_at_utc ?? undefined}>{t("trades.etrm.booked", { ref: row.etrm_booking_id ?? "" })}</span>}
            {state === "differs" && (
              <button type="button" className="link-button" data-etrm-differs={row.deal_key} title={t("trades.etrm.differs_hint")} onClick={onOpenClose}>
                <span className="limit-badge" data-status="watch">{t("trades.etrm.differs")}</span>
              </button>
            )}
            {canWrite && canMakeTicket(row) && (
              <button type="button" className="link-button" data-etrm-ticket-make={row.deal_key} onClick={() => makeTicket([row.deal_key])}>
                {" "}{t("deals.ticket_make")}
              </button>
            )}
            {canWrite && canMakeTicketAgain(row) && (
              <button type="button" className="link-button" data-etrm-ticket-again={row.deal_key} title={t("deals.ticket_again_hint")} onClick={() => makeTicket([row.deal_key], true)}>
                {" "}{t("deals.ticket_again")}
              </button>
            )}
          </span>
        );
      },
    },
    {
      id: "decision",
      header: t("trades.col.decision"),
      value: (row) => decisionText(row.decision, t),
      render: (row) =>
        canWrite && row.status === "live" ? (
          <Select
            aria-label={t("trades.col.decision")}
            value={decisionValue(row.decision)}
            onChange={(value) => linkDecision(row, value)}
            options={
              row.decision && !decisions.some((item) => decisionValue(item) === decisionValue(row.decision))
                ? [...decisionOptions, { value: decisionValue(row.decision), label: decisionText(row.decision, t) }]
                : decisionOptions
            }
          />
        ) : (
          <span data-trade-decision={decisionValue(row.decision) || undefined}>{decisionText(row.decision, t) || "–"}</span>
        ),
      priority: "secondary",
    },
    {
      id: "source",
      header: t("deals.col.source"),
      value: (row) => dealSourceText(row, t),
      cellTitle: (row) => row.change_reason ?? undefined,
      priority: "secondary",
    },
    {
      id: "position_kind",
      header: t("deals.col.position_kind"),
      value: (row) => row.position_kind?.kind ?? "",
      cellTitle: (row) => positionKindText(row.position_kind, t),
      render: (row) =>
        canWrite && row.position_kind ? (
          <Select
            aria-label={t("deals.col.position_kind")}
            value={row.position_kind.basis === "entered_by_hand" ? row.position_kind.kind : ""}
            onChange={(value) => setKind(row, value)}
            options={[
              { value: "", label: row.position_kind.basis === "entered_by_hand" ? t("deals.kind.by_rule") : t(`deals.kind.${row.position_kind.kind}`) },
              { value: "physical", label: t("deals.kind.physical_hand") },
              { value: "financial", label: t("deals.kind.financial_hand") },
            ]}
          />
        ) : (
          <span data-position-kind={row.position_kind?.kind}>{row.position_kind ? t(`deals.kind.${row.position_kind.kind}`) : "–"}</span>
        ),
      priority: "secondary",
    },
  ];

  const choice = (values: string[] | undefined, all: string) => [
    { value: "", label: all },
    ...(values ?? []).map((value) => ({ value, label: value })),
  ];
  const field = (key: keyof ManualDealInput) => (event: { target: { value: string } }) =>
    changePhone({ ...manual, [key]: event.target.value });
  const unverified = (formats.data?.formats ?? []).filter((item) => !item.verified);
  const ticketable = ticketableKeys(data?.deals ?? []);
  const changePhone = (next: ManualDealInput) => {
    setDuplicates(null);
    setManual(next);
  };
  const feeds = feedState(data?.feeds);

  return (
    <section className="workspace-panel span-3 desk-panel" aria-labelledby="trades-title" data-trades="true">
      <PanelHeader
        headingId="trades-title"
        title={t("trades.title")}
        meta={
          <span data-trade-feeds={feeds.state}>
            {feeds.state === "not_connected" && <StatusBadge tone="info">{t("trades.feed.not_connected")}</StatusBadge>}
            {feeds.state === "delayed" && <StatusBadge tone="watch">{t("trades.feed.delayed", { names: feeds.delayed.join(", ") })}</StatusBadge>}
            {feeds.state === "live" && <StatusBadge tone="ok">{t("trades.feed.live")}</StatusBadge>}{" "}
            <small className="muted">
              {data?.feeds?.last_file_at_utc ? <Instant value={data.feeds.last_file_at_utc} prefix={t("trades.feed.last_file")} /> : t("trades.feed.no_file")}
              {data?.feeds?.watched_folder ? ` · ${t("trades.feed.watched_folder")}` : ""}
            </small>
          </span>
        }
      />
      <div className="ds-form-grid" role="group" aria-label={t("deals.filters")}>
        <Field label={t("deals.day")}>
          <PeriodPicker label={t("deals.day")} value={day} onChange={(value) => setDay(value || todayIso())} />
        </Field>
        <Field label={t("deals.col.trader")}>
          <Select value={trader} onChange={setTrader} options={choice(data?.choices.traders, t("deals.all_traders"))} />
        </Field>
        <Field label={t("deals.col.hub")}>
          <Select value={hub} onChange={setHub} options={choice(data?.choices.hubs, t("deals.all_hubs"))} />
        </Field>
        <Field label={t("deals.venue")}>
          <Select value={venue} onChange={setVenue} options={choice(data?.choices.venues, t("deals.all_venues"))} />
        </Field>
      </div>

      {data && data.unreadable.length > 0 && (
        <div className="deal-unreadable" role="region" aria-label={t("deals.unreadable_title")} data-deal-unreadable={data.unreadable.length}>
          <h3>
            <StatusBadge tone="breach">{data.unreadable.length}</StatusBadge> {t("deals.unreadable_title")}
          </h3>
          <ul>
            {data.unreadable.map((problem) => (
              <li key={problem.problem_id} data-record="deal-problem">
                <span title={problem.raw}>{t("deals.unreadable_line", { file: problem.file_name, line: problem.line })}</span>{" "}
                {t(`deals.problem.${problem.code}`, { defaultValue: problem.message, field: problem.field ?? "", value: problem.value ?? "" })}
                {canWrite && resolving?.id !== problem.problem_id && (
                  <>
                    {" "}
                    <button type="button" className="link-button" onClick={() => setResolving({ id: problem.problem_id, note: "" })}>
                      {t("deals.resolve")}
                    </button>
                  </>
                )}
                {resolving?.id === problem.problem_id && (
                  <span className="ds-field-inline">
                    <input
                      aria-label={t("deals.resolve_prompt")}
                      placeholder={t("deals.resolve_prompt")}
                      value={resolving.note}
                      onChange={(event) => setResolving({ id: problem.problem_id, note: event.target.value })}
                    />
                    <button type="button" disabled={resolving.note.trim().length < 3} onClick={() => resolve(problem, resolving.note)}>
                      {t("deals.resolve_save")}
                    </button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {read.loading && !data ? (
        <Skeleton label={t("deals.loading")} rows={6} />
      ) : (
        <DataGrid
          id="trades"
          label={t("trades.title")}
          columns={columns}
          rows={data?.deals ?? []}
          rowKey={(row) => row.deal_key}
          density="compact"
          defaultSort={{ columnId: "time", direction: "descending" }}
          rowAttributes={(row) => ({ "data-record": "deal", "data-deal-origin": row.origin, "data-deal-status": row.status })}
          empty={t("trades.empty")}
          maxHeight="28rem"
        />
      )}
      {assigning && (
        <div className="ds-form-grid" role="group" aria-label={t("trades.assign_title", { ref: refOf.get(assigning.row.deal_key) ?? assigning.row.deal_key })} data-trade-assign-form={assigning.row.deal_key}>
          <Field label={t("deals.col.trader")}>
            <input value={assigning.trader} maxLength={128} onChange={(event) => setAssigning({ ...assigning, trader: event.target.value })} />
          </Field>
          <Field label={t("deals.book")}>
            <Select value={assigning.book} onChange={(value) => setAssigning({ ...assigning, book: value })} options={bookOptions} />
          </Field>
          <div className="ds-form-grid-action desk-actions">
            <Button variant="primary" disabled={busy || !assigning.trader.trim() || !assigning.book} onClick={saveAssignment}>{t("trades.assign_save")}</Button>
            <Button onClick={() => setAssigning(null)}>{t("trades.assign_cancel")}</Button>
          </div>
        </div>
      )}
      {history && (
        <details open className="scope-fold" data-deal-history-panel="true">
          <summary>{t("deals.history_title", { key: history[0]?.deal_key ?? "" })}</summary>
          <ol>
            {history.map((row) => (
              <li key={row.version}>
                {t("trades.history_line", {
                  version: row.version,
                  status: t(`deals.status.${row.status}`),
                  trader: row.trader,
                  book: row.book_id ?? "",
                  source: dealSourceText(row, t),
                })}
                {row.change_reason ? ` · ${row.change_reason}` : ""}
              </li>
            ))}
          </ol>
          <button type="button" onClick={() => setHistory(null)}>{t("deals.close")}</button>
        </details>
      )}

      <div className="ds-form-grid" role="group" aria-label={t("deals.actions")}>
        <Field label={t("deals.book")}>
          <Select value={chosenBook} onChange={setBook} options={bookOptions} />
        </Field>
        <Field label={t("deals.format")} hint={unverified.length ? t("deals.formats_unverified") : undefined}>
          <Select
            value={format}
            onChange={setFormat}
            options={[{ value: "", label: t("deals.format_auto") }, ...(formats.data?.formats ?? []).map((item) => ({ value: item.name, label: item.title }))]}
          />
        </Field>
        {canWrite && (
          <Field label={t("deals.import")}>
            <FileDrop
              inputRef={fileRef}
              prompt={t("deals.import_drop")}
              chooseLabel={t("files.choose")}
              accept=".csv,.txt,text/csv"
              inputData={{ "data-deal-import": "true" }}
              disabled={busy || !chosenBook}
              onFiles={(files) => importFile(files[0])}
            />
          </Field>
        )}
        <div className="ds-form-grid-action desk-actions">
          {canWrite && ticketable.length > 0 && (
            <Button onClick={() => makeTicket(ticketable)} disabled={busy} data-etrm-ticket="day">{t("deals.ticket_make_all", { count: ticketable.length })}</Button>
          )}
          <Button onClick={() => api.downloadEtrmSheet(day, "xlsx").catch(fail)} data-etrm-sheet="xlsx">{t("deals.etrm_sheet_xlsx")}</Button>
          <Button onClick={() => api.downloadEtrmSheet(day, "csv").catch(fail)} data-etrm-sheet="csv">{t("deals.etrm_sheet_csv")}</Button>
          <Button onClick={() => api.downloadDealBlotter(filters).catch(fail)}>{t("trades.csv")}</Button>
        </div>
      </div>
      {busy && <p role="status">{t("deals.working")}</p>}
      {message && <p role="status">{message}</p>}

      {canWrite && (
        <details className="scope-fold" data-deal-phone="true">
          <summary>{t("deals.phone_title")}</summary>
          <p className="muted">{t("deals.phone_hint")}</p>
          <div className="ds-form-grid">
            <Field label={t("deals.col.counterparty")}><input value={manual.counterparty ?? ""} onChange={field("counterparty")} /></Field>
            <Field label={t("deals.col.side")}>
              <Select value={manual.side ?? "buy"} onChange={(value) => changePhone({ ...manual, side: value as "buy" | "sell" })} options={[{ value: "buy", label: t("deals.side.buy") }, { value: "sell", label: t("deals.side.sell") }]} />
            </Field>
            <Field label={t("deals.col.hub")}>
              <Select value={manual.hub ?? ""} onChange={(value) => changePhone({ ...manual, hub: value, price_unit: value === "NBP" ? "GBp/th" : "EUR/MWh", volume_unit: value === "NBP" ? "th/d" : manual.volume_unit })} options={[{ value: "", label: "–" }, ...["NBP", "TTF", "ZTP", "THE", "PEG", "PVB"].map((code) => ({ value: code, label: code }))]} />
            </Field>
            <Field label={t("deals.col.period")} hint={t("deals.period_hint")}><input value={manual.product ?? ""} onChange={field("product")} /></Field>
            <Field label={t("deals.col.volume")}><input inputMode="decimal" value={manual.volume ?? ""} onChange={field("volume")} /></Field>
            <Field label={t("deals.volume_unit")}>
              <Select value={manual.volume_unit ?? "MWh/d"} onChange={(value) => changePhone({ ...manual, volume_unit: value })} options={["MWh/d", "MW", "MWh", "th/d"].map((unit) => ({ value: unit, label: unit }))} />
            </Field>
            <Field label={t("deals.col.price")}><input inputMode="decimal" value={manual.price ?? ""} onChange={field("price")} /></Field>
            <Field label={t("deals.price_unit")}>
              <Select value={manual.price_unit ?? "EUR/MWh"} onChange={(value) => changePhone({ ...manual, price_unit: value })} options={["EUR/MWh", "GBp/th"].map((unit) => ({ value: unit, label: unit }))} />
            </Field>
            <Field label={t("deals.physical")}>
              <Select value={manual.physical ? "yes" : "no"} onChange={(value) => changePhone({ ...manual, physical: value === "yes" })} options={[{ value: "yes", label: t("deals.physical_yes") }, { value: "no", label: t("deals.physical_no") }]} />
            </Field>
            <Field label={t("deals.phone_trade_time")} hint={t("deals.phone_trade_time_hint")}>
              <PeriodPicker kind="datetime" label={t("deals.phone_trade_time")} value={phoneTime} clearable placeholder={t("deals.phone_trade_time_hint")} onChange={(value) => { setDuplicates(null); setPhoneTime(value); }} />
            </Field>
            <Field label={t("deals.col.trader")} hint={t("deals.phone_trader_hint")}><input value={manual.trader ?? ""} onChange={field("trader")} /></Field>
            <Field label={t("deals.book")}>
              <Select value={manual.book || chosenBook} onChange={(value) => changePhone({ ...manual, book: value })} options={bookOptions} />
            </Field>
            <Field label={t("deals.phone_call_reference")} hint={t("deals.phone_call_hint")}><input value={manual.call_reference ?? ""} maxLength={200} onChange={field("call_reference")} /></Field>
            <Field label={t("trades.col.decision")} hint={t("trades.phone_decision_hint")}>
              <Select value={phoneDecision} onChange={setPhoneDecision} options={decisionOptions} />
            </Field>
            <div className="ds-form-grid-action">
              <button type="button" disabled={busy || !manual.counterparty?.trim() || !manual.hub || !manual.product || !manual.price || !manual.volume || !(manual.book || chosenBook)} onClick={() => savePhone()}>
                {t("deals.phone_save")}
              </button>
            </div>
          </div>
          {duplicates && (
            <div role="alert" className="deal-unreadable" data-deal-duplicate={duplicates.length}>
              <p><strong>{t("trades.same_twice")}</strong> {t("deals.phone_duplicate")}</p>
              <ul>
                {duplicates.map((trade) => (
                  <li key={trade.deal_key}>
                    <Instant value={trade.trade_time_utc} /> · {trade.venue} {trade.venue_trade_id} · {dealSourceText(trade, t)}
                  </li>
                ))}
              </ul>
              <button type="button" disabled={busy} data-deal-keep-both="true" onClick={() => savePhone(true)}>{t("deals.phone_keep_both")}</button>{" "}
              <button type="button" disabled={busy} onClick={() => setDuplicates(null)}>{t("deals.phone_dont_save")}</button>
            </div>
          )}
        </details>
      )}

      <nav className="commercial-handoff-actions inline-links" aria-label={t("trades.handoffs")}>
        <button type="button" className="link-button" data-open-close="true" onClick={onOpenClose}>{t("trades.open_close")}</button>
      </nav>
    </section>
  );
}
