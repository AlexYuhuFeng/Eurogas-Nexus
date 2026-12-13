import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

import { api } from "@/api/client";
import type { DealPnlRowDTO, OpenDifferenceDTO, PackScheduleDTO } from "@/api/deals";
import { readKey, useCachedRead } from "@/app/data/readCache";
import { Button, DataGrid, Field, FileDrop, PeriodPicker, Select, StatusBadge, type DataGridColumn } from "@/components/ui";

import { closeNeedsNote, differenceText, shownDecimal, todayIso } from "@/app/model/dealCaptureModel";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** The times a scheduled pack may go, every half hour from 16:00 to 22:00. */
const SCHEDULE_TIMES = Array.from({ length: 13 }, (_, index) => `${String(16 + Math.floor(index / 2)).padStart(2, "0")}:${index % 2 ? "30" : "00"}`);

/**
 * Book → Close the business day: the close against the ETRM's bookings (D44). Step 1
 * reads the ETRM's bookings export (stored; the latest booking of each id counts), each booking
 * replacing its provisional trade; step 2 lists only the open differences (fields differ, not
 * booked, in the ETRM only), each with "Take the ETRM's booking" where there is one to take; step
 * 3 closes the day, with a note while any difference is open. Then the day's P&L as a desk
 * estimate and the daily pack. The trades themselves are on Book → Trades, which this page links
 * to and does not repeat (rule 9).
 */
export function EndOfDayPanel({ t, canWrite, canReadLimits, onOpenTrades }: { t: Translate; canWrite: boolean; canReadLimits: boolean; onOpenTrades: () => void }) {
  const { i18n } = useTranslation();
  const language = i18n.language;
  const [day, setDay] = useState(todayIso);
  const [closeNote, setCloseNote] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [packLanguages, setPackLanguages] = useState<string[]>(["en", "zh-CN"]);
  const bookings = useCachedRead(readKey("/desk/deals/etrm-bookings", { day }), (signal) =>
    api.etrmBookings(day, { signal }).then((response) => response.data),
  );
  const pnl = useCachedRead(readKey("/desk/deals/pnl", { day }), (signal) => api.dealPnl(day, { signal }).then((response) => response.data));
  const schedule = useCachedRead(readKey("/desk/deals/pack-schedule"), (signal) =>
    api.dailyPackSchedule({ signal }).then((response) => response.data),
  );
  const fail = (caught: unknown) => setMessage(caught instanceof Error ? caught.message : String(caught));

  const readFile = (file: File | null) => {
    if (!file) return;
    setBusy(true);
    setMessage(null);
    api
      .readEtrmBookings(file)
      .then((response) => {
        const report = response.data.import;
        setMessage(report.file_refused
          ? t("eod.bookings_refused", { file: response.data.file_name, reason: report.file_refused })
          : t("eod.bookings_imported", {
              file: response.data.file_name,
              created: report.created,
              updated: report.updated,
              unchanged: report.unchanged,
              refused: report.refused.length,
            }));
        bookings.refresh();
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const take = (item: OpenDifferenceDTO) => {
    setBusy(true);
    setMessage(null);
    api
      .takeEtrmBooking(day, item.id)
      .then((response) => {
        setMessage(t("eod.taken", { booking: response.data.etrm_booking_id, deal: response.data.deal_key }));
        bookings.refresh();
        pnl.refresh();
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const differences = bookings.data?.differences ?? [];
  const needsNote = closeNeedsNote(differences, closeNote);

  const close = () => {
    setBusy(true);
    setMessage(null);
    api
      .closeDealDay({ day, note: closeNote.trim() || undefined })
      .then((response) => {
        setMessage(t("eod.closed_message", { who: response.data.closed_by, count: response.data.differences, provisional: response.data.provisional }));
        bookings.refresh();
        pnl.refresh();
      })
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const send = (kinds: string[]) => {
    setBusy(true);
    setMessage(null);
    api
      .sendDailyPack({ day, kinds, languages: packLanguages })
      .then((response) => setMessage(t("eod.pack_queued", { count: response.data.queued.length })))
      .catch(fail)
      .finally(() => setBusy(false));
  };

  const saveSchedule = (next: PackScheduleDTO) => {
    api
      .saveDailyPackSchedule({ enabled: next.enabled, at_local: next.at_local, timezone: next.timezone, weekdays: next.weekdays, kinds: next.kinds, languages: next.languages })
      .then(() => schedule.refresh())
      .catch(fail);
  };

  const diffColumns: DataGridColumn<OpenDifferenceDTO>[] = [
    { id: "kind", header: t("eod.col.kind"), value: (row) => row.kind, render: (row) => <span className="limit-badge" data-status={row.kind === "field_differs" ? "watch" : "breach"}>{t(`eod.kind.${row.kind}`)}</span>, rowHeader: true },
    { id: "hub", header: t("deals.col.hub"), value: (row) => row.hub ?? "" },
    { id: "period", header: t("deals.col.period"), value: (row) => row.product ?? "" },
    { id: "deal", header: t("eod.col.deal"), value: (row) => row.deal_key ?? "" },
    { id: "etrm", header: t("eod.col.etrm"), value: (row) => row.etrm_booking_id ?? "" },
    { id: "detail", header: t("eod.col.detail"), value: (row) => differenceText(row, t) },
    {
      id: "take",
      header: t("eod.col.action"),
      value: () => "",
      render: (row) => canWrite && row.can_take
        ? <Button disabled={busy} data-eod-take={row.id} onClick={() => take(row)}>{t("eod.take")}</Button>
        : null,
      keepWhenEmpty: true,
    },
  ];

  const pnlColumns = useMemo<DataGridColumn<DealPnlRowDTO>[]>(() => [
    { id: "trader", header: t("deals.col.trader"), value: (row) => row.trader, rowHeader: true, span: true },
    { id: "hub", header: t("deals.col.hub"), value: (row) => row.hub },
    { id: "day", header: t("eod.col.day"), type: "number", value: (row) => Number(row.day), format: (_v, row) => shownDecimal(row.day, language, 0) },
    { id: "mtd", header: t("eod.col.mtd"), type: "number", value: (row) => Number(row.mtd), format: (_v, row) => shownDecimal(row.mtd, language, 0) },
    { id: "ytd", header: t("eod.col.ytd"), type: "number", value: (row) => Number(row.ytd), format: (_v, row) => shownDecimal(row.ytd, language, 0) },
    { id: "currency", header: t("eod.col.currency"), value: (row) => row.currency },
  ], [t, language]);

  const status = bookings.data?.status ?? pnl.data?.status;
  const read = bookings.data?.read ?? null;
  const current = schedule.data;
  const download = (kind: "management" | "risk", lang: "en" | "zh-CN", format: "pdf" | "xlsx") =>
    api.downloadDailyPack(day, kind, lang, format).catch(fail);

  return (
    <section className="workspace-panel span-3 desk-panel" aria-labelledby="eod-title" data-end-of-day="true">
      <h2 id="eod-title">{t("eod.title")}</h2>
      <div className="ds-form-grid">
        <Field label={t("deals.day")}>
          <PeriodPicker label={t("deals.day")} value={day} onChange={(value) => { setDay(value || todayIso()); setCloseNote(""); setMessage(null); }} />
        </Field>
      </div>
      <p className="desk-status" data-day-status={status?.closed ? "closed" : "estimate"}>
        <StatusBadge tone={status?.closed ? "ok" : "info"}>
          {status?.closed && status.closes.length
            ? t("deals.status_closed", { who: status.closes[status.closes.length - 1].closed_by })
            : t("deals.status_estimate")}
        </StatusBadge>
      </p>

      <h3>{t("eod.step_bookings")}</h3>
      <div className="ds-form-grid">
        <Field label={t("eod.bookings_file")} hint={t("eod.bookings_hint")}>
          <FileDrop
            prompt={t("eod.bookings_drop")}
            chooseLabel={t("files.choose")}
            accept=".csv,text/csv"
            inputData={{ "data-etrm-bookings-file": "true" }}
            disabled={busy || !canWrite}
            onFiles={(files) => readFile(files[0] ?? null)}
          />
        </Field>
      </div>
      <p className="muted" data-etrm-bookings-read={read ? "true" : "false"}>
        {read
          ? t("eod.bookings_read", { file: read.file_name, at: read.read_at_utc.slice(0, 16).replace("T", " "), count: read.bookings, cancelled: read.cancelled })
          : t("eod.bookings_not_read")}
        {bookings.data && ` ${t("eod.booked_count", { booked: bookings.data.booked, trades: bookings.data.trades, provisional: bookings.data.provisional })}`}
        {" "}
        <button type="button" className="link-button" data-open-trades="true" onClick={onOpenTrades}>{t("eod.open_trades")}</button>
      </p>

      <h3>{t("eod.step_differences")}</h3>
      <div data-eod-result="true">
        <DataGrid
          id="eod-differences"
          label={t("eod.differences")}
          columns={diffColumns}
          rows={differences}
          rowKey={(row) => row.id}
          density="compact"
          empty={t("eod.no_differences")}
          rowAttributes={(row) => ({ "data-record": "eod-difference", "data-kind": row.kind })}
        />
      </div>

      {canWrite && (
        <>
          <h3>{t("eod.step_close")}</h3>
          <div className="ds-form-grid">
            <Field label={t("eod.close_note")} hint={differences.length ? t("eod.close_note_required") : t("eod.close_note_optional")}>
              <input value={closeNote} data-eod-close-note="true" onChange={(event) => setCloseNote(event.target.value)} />
            </Field>
            <div className="ds-form-grid-action">
              <Button variant="primary" data-eod-close="true" disabled={busy || needsNote} onClick={close}>
                {needsNote ? t("eod.close_needs_note", { count: differences.length }) : t("eod.close")}
              </Button>
            </div>
          </div>
        </>
      )}

      <h3>{t("eod.pnl_title")}</h3>
      <p className="muted">{t("eod.pnl_method")}</p>
      {pnl.data?.simulated_marks && <p className="desk-status"><StatusBadge tone="simulated">{t("eod.simulated")}</StatusBadge></p>}
      <DataGrid id="deal-pnl" label={t("eod.pnl_title")} columns={pnlColumns} rows={pnl.data?.by_trader_hub ?? []} rowKey={(row) => `${row.book_id}:${row.trader}:${row.hub}:${row.currency}`} density="compact" empty={t("eod.pnl_empty")} />
      {(pnl.data?.not_valued.length ?? 0) > 0 && <p className="muted">{t("eod.not_valued", { count: pnl.data?.not_valued.length })}</p>}

      <h3>{t("eod.pack_title")}</h3>
      <p className="muted">{t("eod.pack_hint")}</p>
      <div className="desk-pack-rows" role="group" aria-label={t("eod.pack_title")}>
        {(["management", "risk"] as const).filter((kind) => kind === "management" || canReadLimits).map((kind) => (
          <div key={kind} className="desk-actions" data-pack-kind={kind}>
            <strong className="desk-actions-label">{t(`eod.pack.${kind}`)}</strong>
            {(["en", "zh-CN"] as const).map((lang) => (
              <span key={lang} className="desk-actions">
                <Button onClick={() => void download(kind, lang, "pdf")}>{t(`eod.pack_pdf_${lang === "en" ? "en" : "zh"}`)}</Button>
                <Button onClick={() => void download(kind, lang, "xlsx")}>{t(`eod.pack_xlsx_${lang === "en" ? "en" : "zh"}`)}</Button>
              </span>
            ))}
          </div>
        ))}
      </div>
      {canWrite && (
        <div className="ds-form-grid">
          <Field label={t("eod.pack_languages")}>
            <Select
              value={packLanguages.join(",")}
              onChange={(value) => setPackLanguages(value.split(","))}
              options={[
                { value: "en,zh-CN", label: t("eod.lang_both") },
                { value: "en", label: t("eod.lang_en") },
                { value: "zh-CN", label: t("eod.lang_zh") },
              ]}
            />
          </Field>
          <div className="ds-form-grid-action desk-actions">
            <Button disabled={busy} data-pack-send="management" onClick={() => send(["management"])}>{t("eod.send_management")}</Button>
            {canReadLimits && <Button disabled={busy} data-pack-send="risk" onClick={() => send(["management", "risk"])}>{t("eod.send_both")}</Button>}
          </div>
          {current && Object.values(current.recipients ?? {}).every((count) => count === 0) && (
            <p className="muted">{t("eod.no_recipients")}</p>
          )}
        </div>
      )}
      {canWrite && current && (
        <details className="scope-fold" data-pack-schedule="true">
          <summary>{current.enabled ? t("eod.schedule_on", { at: current.at_local, zone: current.timezone }) : t("eod.schedule_off")}</summary>
          <div className="ds-form-grid">
            <Field label={t("eod.schedule_enabled")}>
              <Select value={current.enabled ? "on" : "off"} onChange={(value) => saveSchedule({ ...current, enabled: value === "on" })} options={[{ value: "off", label: t("eod.off") }, { value: "on", label: t("eod.on") }]} />
            </Field>
            <Field label={t("eod.schedule_time")}>
              <Select value={current.at_local} onChange={(value) => saveSchedule({ ...current, at_local: value })} options={SCHEDULE_TIMES.map((time) => ({ value: time, label: time }))} />
            </Field>
            <Field label={t("eod.schedule_zone")}>
              <Select value={current.timezone} onChange={(value) => saveSchedule({ ...current, timezone: value })} options={["Europe/London", "Europe/Amsterdam", "Europe/Berlin", "Asia/Shanghai", "UTC"].map((zone) => ({ value: zone, label: zone }))} />
            </Field>
          </div>
        </details>
      )}
      {busy && <p role="status">{t("deals.working")}</p>}
      {message && <p role="status">{message}</p>}
    </section>
  );
}
