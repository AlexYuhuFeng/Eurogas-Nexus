/**
 * Gas days, the what-if on the whole book (WB-10): the desk names a change (a line of the book
 * goes or arrives later, a line or a route is out, a cargo that is not in the book is added)
 * and what the plan may use, and reads what
 * it costs with the best plan and the steps that answer it. The book is read and planned by
 * the server for this question only (`POST /api/desk/whole-book/what-if`): nothing is stored,
 * nothing here trades, books or nominates (AGENTS.md rule 8), and nothing is recomputed here.
 */
import { useCallback, useState } from "react";

import { ApiError, api } from "@/api/client";
import type { WholeBookAddCargoBody, WholeBookAppliedChangeDTO, WholeBookCargoChoicesDTO, WholeBookChangeBody, WholeBookChoicesDTO, WholeBookFixed, WholeBookWhatIfDTO } from "@/api/wholeBook";
import { daySpan, moneyText, nowStepKey, priceText, quantityText, signedMoney, splitPlans, stockText } from "@/app/model/wholeBookModel";
import {
  MAX_CHANGES,
  appliedKey,
  cargoBody,
  cargoPlaces,
  changeBody,
  emptyCargo,
  emptyDraft,
  impactKind,
  limitsAsk,
  movedMwh,
  openLimits,
  question,
  targetOptions,
  toggled,
  type CargoDraft,
  type ChangeDraft,
  type ChangeKind,
  type LimitsDraft,
  type PriceBasisDraft,
  type PriceIndexDraft,
} from "@/app/model/wholeBookWhatIfModel";
import { formatGasDay } from "@/app/time/timeFormat";
import { useInstantFormatter } from "@/app/time/useInstant";
import { Exceptions, Hedges, Now } from "@/components/operations/WholeBookSteps";
import { Button, EmptyState, Field, Select, Skeleton, StatusBadge, Toolbar } from "@/components/ui";

type Translate = (key: string, options?: Record<string, unknown>) => string;

const KINDS: readonly ChangeKind[] = ["cancel", "delay", "outage"];
const ADD_CARGO = "add_cargo";
const PRICE_BASES: readonly PriceBasisDraft[] = ["none", "fixed", "index"];
const INDEX_PRODUCTS: readonly PriceIndexDraft[] = ["pricing_month", "month_ahead", "day_ahead"];

const mwhText = (mwh: number) => stockText(Math.abs(mwh));

/** A change as it was applied: what goes, moves or is lost, and what the figure leaves out. */
function Applied({ change, currency, t, language }: { change: WholeBookAppliedChangeDTO; currency: string; t: Translate; language: string }) {
  const days = change.first_day && change.last_day ? daySpan(change.first_day, change.last_day, language) : "";
  return (
    <li className="wb-text" data-whole-book="asked" data-change={change.kind}>
      {t(appliedKey(change), { name: change.label, days, count: change.days ?? 0, pct: change.available_pct ?? 0, quantity: mwhText(change.mwh) })}
      {change.kind === "delay" && (change.after_plan_mwh ?? 0) > 0.5 && <span className="wb-meta muted"> {t("wholebook.whatif.after_plan", { quantity: mwhText(change.after_plan_mwh ?? 0) })}</span>}
      {change.kind === "add_cargo" ? <AddedCargo change={change} currency={currency} t={t} language={language} /> : change.priced === false && <span className="wb-meta muted"> {t("wholebook.whatif.not_priced")}</span>}
      {change.ending && (
        <span className="wb-meta muted">
          {" "}
          {t("wholebook.whatif.ending", { fee: moneyText(change.ending.fee, currency), count: change.ending.notice_days, day: formatGasDay(change.ending.first_day, language) })}
        </span>
      )}
    </li>
  );
}

/** An added cargo as the server took it: its size, what it costs, and where the best plan sends it by gas day. */
function AddedCargo({ change, currency, t, language }: { change: WholeBookAppliedChangeDTO; currency: string; t: Translate; language: string }) {
  const size = change.size;
  const price = change.price;
  return (
    <span data-whole-book="added-cargo">
      {size?.given === "volume" && (
        <span className="wb-meta muted">
          {" "}
          {t(size.factor_given ? "wholebook.whatif.cargo.converted_given" : "wholebook.whatif.cargo.converted", {
            volume: Math.round(size.volume_m3 ?? 0).toLocaleString("en-GB"),
            factor: size.mwh_per_m3 ?? 0,
            quantity: mwhText(size.energy_mwh),
          })}
        </span>
      )}
      {(change.gas_in_kind_mwh ?? 0) > 0.5 && <span className="wb-meta muted"> {t("wholebook.whatif.cargo.in_kind", { quantity: mwhText(change.gas_in_kind_mwh ?? 0) })}</span>}
      {(change.boil_off_mwh ?? 0) > 0.5 && <span className="wb-meta muted"> {t("wholebook.whatif.cargo.boil_off", { quantity: mwhText(change.boil_off_mwh ?? 0) })}</span>}
      {price && price.cost_per_mwh !== undefined ? (
        <span className="wb-meta">
          {" "}
          {t("wholebook.whatif.cargo.cost", { words: price.words, cost: moneyText(price.cost ?? 0, currency), price: priceText(price.cost_per_mwh), currency })}
          {price.input_class === "simulated" && ` · ${t("wholebook.simulated")}`}
        </span>
      ) : (
        <span className="wb-meta muted"> {t(price ? "wholebook.whatif.cargo.price_unread" : "wholebook.whatif.cargo.no_price")}</span>
      )}
      {change.planned && change.planned.length > 0 && (
        <span className="wb-meta" data-whole-book="added-cargo-planned">
          {" "}
          {t("wholebook.whatif.cargo.planned")}{" "}
          {change.planned
            .map((row) => t("wholebook.whatif.cargo.planned_day", { day: formatGasDay(row.day, language), sent: mwhText(row.send_out_mwh), tank: mwhText(row.tank_mwh) }))
            .join("; ")}
        </span>
      )}
    </span>
  );
}

/** The form for a cargo to add: where, how big, when, how fast, and at what price. */
function CargoForm({ cargo, draft, setDraft, books, t, language }: { cargo: WholeBookCargoChoicesDTO; draft: CargoDraft; setDraft: (next: CargoDraft) => void; books: readonly string[]; t: Translate; language: string }) {
  const places = cargoPlaces(cargo);
  const place = places.find((item) => item.value === draft.at);
  const dayOptions = cargo.days.map((day) => ({ value: day, label: formatGasDay(day, language) }));
  return (
    <>
      <Field label={t("wholebook.whatif.cargo.at")} inline>
        <Select value={draft.at} onChange={(at) => setDraft({ ...draft, at })} options={places.map((item) => ({ value: item.value, label: item.label }))} />
      </Field>
      <Field label={t("wholebook.whatif.cargo.size")} inline>
        <input className="wb-input" size={9} inputMode="decimal" maxLength={16} value={draft.size} onChange={(event) => setDraft({ ...draft, size: event.target.value })} />
      </Field>
      <Field label={t("wholebook.whatif.cargo.unit")} inline>
        <Select value={draft.sizeUnit} onChange={(sizeUnit) => setDraft({ ...draft, sizeUnit: sizeUnit as CargoDraft["sizeUnit"] })} options={[{ value: "m3", label: t("wholebook.whatif.cargo.unit.m3") }, { value: "mwh", label: "MWh" }]} />
      </Field>
      <Field label={t("wholebook.whatif.cargo.arrival")} inline>
        <Select value={draft.arrivalDay} onChange={(arrivalDay) => setDraft({ ...draft, arrivalDay, lastDay: draft.lastDay && draft.lastDay < arrivalDay ? "" : draft.lastDay })} options={dayOptions} />
      </Field>
      <Field label={t("wholebook.whatif.cargo.rate")} inline>
        <input
          className="wb-input"
          size={8}
          inputMode="decimal"
          maxLength={16}
          value={draft.rate}
          placeholder={place?.heldRate ? Math.round(place.heldRate).toLocaleString("en-GB") : t("wholebook.whatif.cargo.rate_needed")}
          onChange={(event) => setDraft({ ...draft, rate: event.target.value })}
        />
      </Field>
      {!draft.rate.trim() && place?.heldRate ? (
        <small className="wb-meta muted" data-whole-book="rate-hint">
          {t("wholebook.whatif.cargo.rate_hint", { days: cargo.max_window_days ?? 60 })}
        </small>
      ) : null}
      <Field label={t("wholebook.whatif.cargo.last_day")} inline>
        <Select value={draft.lastDay} onChange={(lastDay) => setDraft({ ...draft, lastDay })} options={[{ value: "", label: t("wholebook.whatif.cargo.last_day_plan") }, ...dayOptions.filter((day) => day.value >= draft.arrivalDay)]} />
      </Field>
      <Field label={t("wholebook.whatif.cargo.price")} inline>
        <Select value={draft.priceBasis} onChange={(priceBasis) => setDraft({ ...draft, priceBasis: priceBasis as PriceBasisDraft })} options={PRICE_BASES.map((basis) => ({ value: basis, label: t(`wholebook.whatif.cargo.basis.${basis}`) }))} />
      </Field>
      {draft.priceBasis === "fixed" && (
        <Field label={t("wholebook.whatif.cargo.fixed")} inline>
          <input className="wb-input" size={7} inputMode="decimal" maxLength={12} value={draft.fixedPrice} onChange={(event) => setDraft({ ...draft, fixedPrice: event.target.value })} />
        </Field>
      )}
      {draft.priceBasis === "index" && (
        <>
          <Field label={t("wholebook.whatif.cargo.index")} inline>
            <Select value={draft.index} onChange={(index) => setDraft({ ...draft, index })} options={cargo.price.indexes.map((index) => ({ value: index, label: index }))} />
          </Field>
          <Field label={t("wholebook.whatif.cargo.product")} inline>
            <Select value={draft.indexProduct} onChange={(indexProduct) => setDraft({ ...draft, indexProduct: indexProduct as PriceIndexDraft })} options={INDEX_PRODUCTS.map((product) => ({ value: product, label: t(`wholebook.whatif.cargo.product.${product}`) }))} />
          </Field>
          {draft.indexProduct === "pricing_month" && (
            <Field label={t("wholebook.whatif.cargo.month")} inline>
              <input className="wb-input" size={7} maxLength={7} placeholder="YYYY-MM" value={draft.pricingMonth} onChange={(event) => setDraft({ ...draft, pricingMonth: event.target.value })} />
            </Field>
          )}
          <Field label={t("wholebook.whatif.cargo.premium")} inline>
            <input className="wb-input" size={6} inputMode="decimal" maxLength={12} value={draft.premium} onChange={(event) => setDraft({ ...draft, premium: event.target.value })} />
          </Field>
        </>
      )}
      {books.length > 0 && (
        <Field label={t("wholebook.whatif.cargo.book")} inline>
          <Select value={draft.book} onChange={(book) => setDraft({ ...draft, book })} options={[{ value: "", label: t("wholebook.whatif.cargo.no_book") }, ...books.map((book) => ({ value: book, label: book }))]} />
        </Field>
      )}
    </>
  );
}

/** The answer: what the change costs with the best plan, then the steps that answer it. */
export function WhatIfAnswer({ found, t, language, nowMs }: { found: WholeBookWhatIfDTO; t: Translate; language: string; nowMs: number }) {
  const formatInstant = useInstantFormatter();
  const { plan, impact, asked } = found;
  const { best } = splitPlans(plan);
  const kind = impactKind(impact);
  const only = asked.changes.length === 0 ? "limits" : "impact";
  const short = movedMwh(impact.short_mwh);
  const unplaced = movedMwh(impact.unplaced_mwh);
  const cashed = movedMwh(impact.imbalance_mwh ?? 0);
  const limits = found.limits_cost;
  // The answer to a what-if is what to do differently: the steps it adds or changes.
  const moved = plan.now ? plan.now.steps.filter((step) => step.status === "new" || step.status === "changed") : [];
  const stand = plan.now ? plan.now.steps.length - moved.length : 0;
  return (
    <div data-whole-book="what-if-answer" aria-live="polite">
      <p className="wb-text">
        <StatusBadge tone={kind === "worse" || short > 0 || unplaced > 0 || cashed > 0 ? "watch" : "ok"}>{t(`wholebook.whatif.${kind}`)}</StatusBadge>{" "}
        {t(`wholebook.whatif.${only}.${kind}`, { amount: moneyText(impact.amount, plan.currency) })}
        {short !== 0 && ` ${t(short > 0 ? "wholebook.whatif.short_more" : "wholebook.whatif.short_less", { quantity: mwhText(short) })}`}
        {unplaced !== 0 && ` ${t(unplaced > 0 ? "wholebook.whatif.unplaced_more" : "wholebook.whatif.unplaced_less", { quantity: mwhText(unplaced) })}`}
        {cashed !== 0 && ` ${t(cashed > 0 ? "wholebook.whatif.cash_out_more" : "wholebook.whatif.cash_out_less", { quantity: mwhText(cashed) })}`}
      </p>
      {asked.changes.length > 0 && (
        <ul className="wb-list">
          {asked.changes.map((change, index) => (
            <Applied key={`${change.kind}|${change.target}|${index}`} change={change} currency={plan.currency} t={t} language={language} />
          ))}
        </ul>
      )}
      {limits && limitsAsk(asked.limits) && (
        <p className="wb-note muted" data-whole-book="limits-cost">
          {Math.round(Math.abs(limits.amount)) === 0 ? t("wholebook.whatif.limits_free") : t("wholebook.whatif.limits_cost", { amount: signedMoney(limits.amount, plan.currency) })}
        </p>
      )}
      {plan.now && moved.length > 0 && <Now now={{ days: plan.now.days, steps: moved, later: 0 }} currency={plan.currency} t={t} language={language} nowMs={nowMs} />}
      {plan.now && (moved.length === 0 || stand > 0) && (
        <p className="wb-note muted" data-whole-book="what-if-stand">
          {[moved.length === 0 ? t("wholebook.whatif.no_step") : null, stand > 0 ? t("wholebook.whatif.stand", { count: stand }) : null].filter(Boolean).join(" ")}
        </p>
      )}
      {found.gone.length > 0 && (
        <p className="wb-note muted" data-whole-book="gone">
          {t("wholebook.whatif.gone")}{" "}
          {found.gone.map((step) => `${t(nowStepKey(step))} ${step.label} ${quantityText(step.mwh, step.day, step.last_day)}, ${daySpan(step.day, step.last_day, language)}`).join("; ")}
        </p>
      )}
      {best && (short !== 0 || unplaced !== 0 || cashed !== 0) && <Exceptions plan={plan} best={best} t={t} language={language} />}
      <Hedges hedges={plan.hedges} currency={plan.currency} t={t} language={language} />
      <p className="wb-note muted">
        {t("wholebook.whatif.as_of", { time: formatInstant(found.as_of_utc, { nowMs })?.text ?? "" })}
        {plan.simulated ? ` · ${t("wholebook.simulated")}` : ""}
      </p>
    </div>
  );
}

export function WholeBookWhatIf({ t, language, nowMs }: { t: Translate; language: string; nowMs: number }) {
  const [choices, setChoices] = useState<WholeBookChoicesDTO | null>(null);
  const [empty, setEmpty] = useState<"no_book" | "not_in_scope" | null>(null);
  const [draft, setDraft] = useState<ChangeDraft | null>(null);
  const [changes, setChanges] = useState<WholeBookChangeBody[]>([]);
  const [cargoes, setCargoes] = useState<WholeBookAddCargoBody[]>([]);
  const [cargoDraft, setCargoDraft] = useState<CargoDraft | null>(null);
  const [adding, setAdding] = useState(false);
  const [limits, setLimits] = useState<LimitsDraft | null>(null);
  const [found, setFound] = useState<WholeBookWhatIfDTO | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<"failed" | "refused" | null>(null);

  /** Read what the book offers to ask about; changes that name what is no longer there go. */
  const read = useCallback(async () => {
    try {
      const offered = (await api.wholeBookWhatIf({})).data;
      setEmpty(offered.empty?.code ?? null);
      setChoices(offered.choices);
      if (!offered.choices) return;
      const named = new Set([...offered.choices.lines, ...offered.choices.routes].map((item) => item.target));
      setChanges((kept) => kept.filter((change) => named.has(change.target)));
      setDraft((kept) => (kept && named.has(kept.target) ? kept : emptyDraft(offered.choices!, kept?.kind ?? "cancel")));
      setLimits((kept) => kept ?? openLimits(offered.choices!));
      const cargo = offered.choices.cargo;
      setCargoDraft((kept) => (cargo ? (kept && cargoPlaces(cargo).some((item) => item.value === kept.at) ? kept : emptyCargo(cargo)) : null));
    } catch {
      setError("failed");
    }
  }, []);

  const ask = useCallback(async () => {
    if (!choices || !limits) return;
    const body = question(changes, limits, choices, cargoes);
    if (!body) return;
    setBusy(true);
    setError(null);
    try {
      const answer = (await api.wholeBookWhatIf(body)).data;
      setFound(answer.what_if);
      setEmpty(answer.empty?.code ?? null);
    } catch (failure) {
      // The book moved under the question (a line it names has gone): read it afresh.
      const refused = failure instanceof ApiError && failure.status === 422;
      setError(refused ? "refused" : "failed");
      setFound(null);
      if (refused) await read();
    } finally {
      setBusy(false);
    }
  }, [cargoes, changes, choices, limits, read]);

  const days = choices?.days ?? [];
  const dayOptions = days.map((day) => ({ value: day, label: formatGasDay(day, language) }));
  const next = draft ? changeBody(draft, days) : null;
  const cargo = choices?.cargo ?? null;
  const nextCargo = adding && cargo && cargoDraft ? cargoBody(cargoDraft, cargo) : null;
  const room = changes.length + cargoes.length < MAX_CHANGES && (!adding || cargoes.length < (cargo?.max_cargoes ?? 0));
  const places = new Map((cargo ? cargoPlaces(cargo) : []).map((item) => [item.value, item.label]));
  const saidCargo = (body: WholeBookAddCargoBody) =>
    t("wholebook.whatif.change.add_cargo", {
      name: places.get(body.at) ?? body.at,
      size: (body.volume_m3 ?? body.energy_mwh ?? 0).toLocaleString("en-GB"),
      unit: body.volume_m3 !== undefined ? t("wholebook.whatif.cargo.unit.m3") : "MWh",
      day: formatGasDay(body.arrival_day ?? cargo?.arrival_day ?? "", language),
    });
  const labels = new Map([...(choices?.lines ?? []), ...(choices?.routes ?? [])].map((item) => [item.target, item.label]));
  const said = (change: WholeBookChangeBody) => {
    const name = labels.get(change.target) ?? change.target;
    if (change.kind === "cancel") return t("wholebook.whatif.change.cancel", { name, day: formatGasDay(change.from_day ?? days[0] ?? "", language) });
    if (change.kind === "delay") return t("wholebook.whatif.change.delay", { name, count: change.days });
    return t("wholebook.whatif.change.outage", { name, pct: change.available_pct, days: daySpan(change.first_day, change.last_day, language) });
  };
  const fixed = (name: WholeBookFixed) => limits && choices && setLimits({ ...limits, fixed: toggled(limits.fixed, name, choices.fixed) });
  return (
    <details data-whole-book="what-if" onToggle={(event) => event.currentTarget.open && !choices && !empty && void read()}>
      <summary className="wb-text">{t("wholebook.whatif.title")}</summary>
      {error && <p className="wb-error" role="alert">{t(`wholebook.whatif.${error}`)}</p>}
      {empty ? (
        <EmptyState compact reason={t(`wholebook.whatif.empty.${empty}`)} />
      ) : !choices || !draft || !limits ? (
        !error && <Skeleton label={t("wholebook.whatif.loading")} rows={2} />
      ) : (
        <>
          <Toolbar
            label={t("wholebook.whatif.change")}
            className="wb-form"
            end={
              <Button
                size="sm"
                variant="quiet"
                disabled={!room || (adding ? !nextCargo : !next)}
                onClick={() => (adding ? nextCargo && setCargoes([...cargoes, nextCargo]) : next && setChanges([...changes, next]))}
              >
                {t("wholebook.whatif.add")}
              </Button>
            }
          >
            <Field label={t("wholebook.whatif.change")} inline>
              <Select
                value={adding ? ADD_CARGO : draft.kind}
                onChange={(picked) => {
                  setAdding(picked === ADD_CARGO);
                  if (picked === ADD_CARGO) return;
                  const kind = picked as ChangeKind;
                  setDraft({ ...emptyDraft(choices, kind), target: targetOptions(choices, kind).some((item) => item.value === draft.target) ? draft.target : emptyDraft(choices, kind).target });
                }}
                options={[...KINDS.map((kind) => ({ value: kind, label: t(`wholebook.whatif.kind.${kind}`) })), ...(cargo ? [{ value: ADD_CARGO, label: t("wholebook.whatif.kind.add_cargo") }] : [])]}
              />
            </Field>
            {adding && cargo && cargoDraft && <CargoForm cargo={cargo} draft={cargoDraft} setDraft={setCargoDraft} books={cargo.books} t={t} language={language} />}
            {!adding && <Field label={t("wholebook.whatif.what")} inline>
              <Select value={draft.target} onChange={(target) => setDraft({ ...draft, target })} options={targetOptions(choices, draft.kind)} />
            </Field>}
            {!adding && draft.kind === "cancel" && (
              <Field label={t("wholebook.whatif.from")} inline>
                <Select value={draft.fromDay} onChange={(fromDay) => setDraft({ ...draft, fromDay })} options={dayOptions} />
              </Field>
            )}
            {!adding && draft.kind === "delay" && (
              <Field label={t("wholebook.whatif.days_later")} inline>
                <input className="wb-input" size={3} inputMode="numeric" maxLength={2} value={draft.days} onChange={(event) => setDraft({ ...draft, days: event.target.value })} />
              </Field>
            )}
            {!adding && draft.kind === "outage" && (
              <>
                <Field label={t("wholebook.whatif.from")} inline>
                  <Select value={draft.firstDay} onChange={(firstDay) => setDraft({ ...draft, firstDay, lastDay: draft.lastDay < firstDay ? firstDay : draft.lastDay })} options={dayOptions} />
                </Field>
                <Field label={t("wholebook.whatif.to")} inline>
                  <Select value={draft.lastDay} onChange={(lastDay) => setDraft({ ...draft, lastDay })} options={dayOptions.filter((day) => day.value >= draft.firstDay)} />
                </Field>
                <Field label={t("wholebook.whatif.available")} inline>
                  <input className="wb-input" size={4} inputMode="numeric" maxLength={3} value={draft.availablePct} onChange={(event) => setDraft({ ...draft, availablePct: event.target.value })} />
                </Field>
              </>
            )}
          </Toolbar>
          {changes.length + cargoes.length > 0 && (
            <ul className="wb-list" data-whole-book="what-if-changes">
              {cargoes.map((body, index) => (
                <li key={`add_cargo|${body.at}|${index}`} className="wb-text" data-change="add_cargo">
                  {saidCargo(body)}{" "}
                  <Button size="sm" variant="quiet" onClick={() => setCargoes(cargoes.filter((_item, at) => at !== index))}>
                    {t("wholebook.whatif.remove")}
                  </Button>
                </li>
              ))}
              {changes.map((change, index) => (
                <li key={`${change.kind}|${change.target}|${index}`} className="wb-text">
                  {said(change)}{" "}
                  <Button size="sm" variant="quiet" onClick={() => setChanges(changes.filter((_item, at) => at !== index))}>
                    {t("wholebook.whatif.remove")}
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <fieldset className="choice-checks" data-whole-book="what-if-hubs">
            <legend>{t("wholebook.whatif.hubs")}</legend>
            {choices.hubs.map((hub) => (
              <label key={hub} className="checkbox-row">
                <input type="checkbox" checked={limits.hubs.includes(hub)} onChange={() => setLimits({ ...limits, hubs: toggled(limits.hubs, hub, choices.hubs) })} />
                <span>{hub}</span>
              </label>
            ))}
          </fieldset>
          {choices.books.length > 1 && (
            <fieldset className="choice-checks" data-whole-book="what-if-books">
              <legend>{t("wholebook.whatif.books")}</legend>
              {choices.books.map((book) => (
                <label key={book} className="checkbox-row">
                  <input type="checkbox" checked={limits.books.includes(book)} onChange={() => setLimits({ ...limits, books: toggled(limits.books, book, choices.books) })} />
                  <span>{book}</span>
                </label>
              ))}
            </fieldset>
          )}
          <fieldset className="choice-checks" data-whole-book="what-if-fixed">
            <legend>{t("wholebook.whatif.fixed")}</legend>
            {choices.fixed.map((name) => (
              <label key={name} className="checkbox-row">
                <input type="checkbox" checked={limits.fixed.includes(name)} onChange={() => fixed(name)} />
                <span>{t(`wholebook.whatif.fixed.${name}`)}</span>
              </label>
            ))}
          </fieldset>
          <Button size="sm" loading={busy} disabled={!question(changes, limits, choices, cargoes)} onClick={() => void ask()}>
            {t("wholebook.whatif.ask")}
          </Button>
          {found && <WhatIfAnswer found={found} t={t} language={language} nowMs={nowMs} />}
          <p className="wb-note muted">{t("wholebook.whatif.note")}</p>
        </>
      )}
    </details>
  );
}
