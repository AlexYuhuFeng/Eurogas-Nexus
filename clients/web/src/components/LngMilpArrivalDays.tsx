import type {
  LngMilpArrivalDayDTO,
  LngMilpArrivalDaysDetailDTO,
  LngMilpHeldArrivalDaysDTO,
} from "@/api/quantApi";
import { formatDayList, resolveArrivalDays } from "@/app/model/lngMilpRequest";
import { Fold } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

function detailOf(held: LngMilpHeldArrivalDaysDTO): LngMilpArrivalDaysDetailDTO | null {
  return "days" in held.detail ? (held.detail as LngMilpArrivalDaysDetailDTO) : null;
}

/**
 * The days a terminal can take an arrival, from the stored ECMWF sea forecast at its approach:
 * the open days as an editable list, the days the weather closes and why, and on demand the
 * limits, the position, the forecast run and the ECMWF attribution (AGENTS.md rules 17-19). A day
 * the forecast does not reach is open and says so; it is never shown as calm.
 */
export function LngMilpArrivalDays({
  t,
  terminalId,
  held,
  typed,
  onType,
}: {
  readonly t: Translate;
  readonly terminalId: string;
  readonly held: LngMilpHeldArrivalDaysDTO;
  readonly typed: string | undefined;
  readonly onType: (text: string | undefined) => void;
}) {
  const resolved = resolveArrivalDays(held, typed);
  const detail = detailOf(held);
  const heldText = held.basis !== "missing" && held.value !== null ? formatDayList(held.value) : "";
  const id = `milp-${terminalId}-available_arrival_days`;
  const mark = resolved.invalid
    ? t("quant.lng_milp.arrival_days_invalid")
    : resolved.handEntered
      ? t("quant.lng_milp.by_hand")
      : held.basis === "indicative"
        ? t("quant.lng_milp.basis_indicative")
        : null;
  const closed: LngMilpArrivalDayDTO[] = detail?.days.filter((day) => day.closed) ?? [];
  const wavesOnLand = detail?.days.some((day) => day.forecast?.wave_state === "land_cell") ?? false;
  const rules = detail?.rules ?? null;
  return (
    <span
      className="decision-assessment-field"
      data-milp-input="available_arrival_days"
      data-basis={held.basis}
    >
      <label className="field-label" htmlFor={id}>
        {t("quant.lng_milp.input_available_arrival_days")}
      </label>
      <input
        id={id}
        type="text"
        value={typed ?? heldText}
        placeholder={held.basis === "missing" ? t("quant.lng_milp.arrival_days_all_open") : undefined}
        onChange={(e) => onType(e.target.value === heldText ? undefined : e.target.value)}
      />
      {mark && <span className="muted" data-milp-mark={mark}>{mark}</span>}
      <Fold
        quiet
        summary={t("quant.lng_milp.terminal_notices")}
        meta={
          detail === null
            ? undefined
            : closed.length > 0
              ? t("quant.lng_milp.weather_closed_count", { count: closed.length })
              : t("quant.lng_milp.weather_none_closed")
        }
      >
        {held.basis === "missing" && <p className="muted">{held.reason}</p>}
        {detail !== null && (
          <>
            {closed.length > 0 && (
              <ul data-milp-weather-closed>
                {closed.map((day) => (
                  <li key={day.day}>
                    {t("quant.lng_milp.weather_day", { day: day.day, date: day.gas_day, reason: day.reason })}
                  </li>
                ))}
              </ul>
            )}
            {detail.notices_not_closing.length > 0 && (
              <p className="muted">
                {t("quant.lng_milp.notices_not_closing", {
                  ids: detail.notices_not_closing.map((item) => item.message_id).join(", "),
                })}
              </p>
            )}
            {detail.window_note && <p className="muted">{detail.window_note}</p>}
            {(detail.not_forecast_days?.length ?? 0) > 0 && (
              <p className="muted">
                {t("quant.lng_milp.weather_not_forecast", {
                  days: formatDayList(detail.not_forecast_days ?? []),
                })}
              </p>
            )}
            {detail.forecast_information_only && (
              <p className="muted">{t("quant.lng_milp.forecast_information_only")}</p>
            )}
            {wavesOnLand && <p className="muted">{t("quant.lng_milp.weather_wave_land")}</p>}
            <ul>
              {rules ? (
                <li data-milp-rules>
                  {t("quant.lng_milp.rules_line", {
                    title: rules.document_title,
                    status: t(`quant.lng_milp.rules_${rules.review_status === "REVIEWED" ? "reviewed" : "unreviewed"}`),
                    due: rules.review_due_on,
                  })}
                  {rules.review_overdue && ` ${t("quant.lng_milp.rules_overdue")}`}
                </li>
              ) : (
                <li>{t("quant.lng_milp.rules_none")}</li>
              )}
              {detail.position && (
                <li>{t("quant.lng_milp.weather_position", { source: detail.position.source })}</li>
              )}
              <li>{held.source}</li>
              {detail.modification_notice && <li>{detail.modification_notice}</li>}
              {detail.attribution && <li data-milp-attribution>{detail.attribution}</li>}
            </ul>
          </>
        )}
      </Fold>
    </span>
  );
}
