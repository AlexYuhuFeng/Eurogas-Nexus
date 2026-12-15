/**
 * Which tier answers a query: deterministic, cheapest and most certain first.
 *
 * 1. `?` in front asks (tier 3) unless the text is a recognised conversion. `=` in front forces the calculator: a conversion, a gas-day
 *    answer or an arithmetic result, or a "not a calculation" line, never anything else.
 * 2. Instant (tier 1, synchronous, no network): a unit or price conversion, arithmetic, a
 *    gas-day/date answer, or a definition question whose subject is a glossary term
 *    ("what is TTF", "TTF 是什么"), which goes to the glossary and never to the model.
 * 3. A cargo question ("if I have a DES cargo 140,000 m3 arriving tomorrow at NWE, how should I
 *    price it?", `cargoQuestion.ts`) is read into its request at once and priced by the server
 *    on Enter (tier 2, `kind: "cargo"`).
 * 3. Looked up (tier 2): a live spread between two hubs ("NBP TTF spread"), the book at a
 *    glance ("what's my portfolio"), a price conversion for a future delivery period (`78 p/th in eur/mwh
 *    jan27`, converted by the server at the forward FX of that period), a price, storage, LNG,
 *    Norway, outages or, with `portfolio.read`, a book look-up (`intent.ts`).
 * 4. A bare glossary term ("hedge ratio", "UMM") shows its definition.
 * 5. A question ("why …", "what's going on …", "…?", "为什么…") or a definition question with
 *    no glossary hit offers Ask (tier 3), which runs only on Enter.
 * Anything else gets no answer row: the navigation results below are the answer.
 */

import { parseCargoQuestion, type CargoQuestion } from "./cargoQuestion.ts";
import { calculate, type Calculation } from "./expression.ts";
import { gasDayAnswer, type GasDayAnswer } from "./gasDay.ts";
import { definitionSubject, findTerm, glossaryAnswer, type GlossaryAnswer, type GlossaryEntry } from "./glossary.ts";
import { lookupIntent, type LookupIntent } from "./intent.ts";
import { splitTrailingPeriod } from "./period.ts";
import { liveSpread, spreadStudy } from "./strategy.ts";
import {
  convertQuery,
  looksLikeConversionQuery,
  looksLikePriceConversionQuery,
  priceConversionParts,
  type Conversion,
  type FxHeld,
} from "./units.ts";
import type { UnitsReferenceDTO } from "../../api/client.ts";

export type Route =
  | { tier: 1; kind: "calc"; calc: Calculation }
  | { tier: 1; kind: "convert"; conversion: Conversion }
  | { tier: 1; kind: "convert-loading"; isPrice: boolean }
  | { tier: 1; kind: "gasday"; answer: GasDayAnswer }
  | { tier: 1; kind: "glossary"; answer: GlossaryAnswer }
  | { tier: 1; kind: "not-calc"; text: string }
  | { tier: 1; kind: "spreads"; text: string }
  | { tier: 2; kind: "lookup"; intent: LookupIntent }
  /** A cargo question ("if I have a DES cargo …, how should I price it?"): priced on Enter. */
  | { tier: 2; kind: "cargo"; question: CargoQuestion; text: string }
  | { tier: 3; kind: "ask"; question: string; forced: boolean }
  | { tier: 0; kind: "none" };

export interface RouteContext {
  units: UnitsReferenceDTO | null;
  fx: FxHeld | null;
  unitsLoading?: boolean;
  fxLoading?: boolean;
  glossary: readonly GlossaryEntry[];
  bookAllowed: boolean;
  zh: boolean;
  now?: Date;
}

const QUESTION_EN = /^(?:what|what's|whats|why|how|when|which|where|who|is|are|was|were|did|does|do|has|have|can|could|should|will|would|explain|summari[sz]e|summary|tell\s+me|give\s+me|show\s+me|compare|any)\b/i;
const QUESTION_ZH = /(为什么|为何|什么|怎么|怎样|如何|是否|吗|呢|哪些|哪个|多少|总结|概括|解释|分析)/;

/** Whether a query reads as a question someone would ask (not a name being typed). */
export function looksLikeQuestion(text: string): boolean {
  const trimmed = text.trim();
  if (trimmed.length < 4) return false;
  if (/[?？]$/.test(trimmed)) return true;
  if (QUESTION_EN.test(trimmed) && trimmed.split(/\s+/).length >= 3) return true;
  if (QUESTION_ZH.test(trimmed) && trimmed.length >= 4) return true;
  return false;
}

export function routeQuery(raw: string, context: RouteContext): Route {
  const text = raw.trim();
  if (!text) return { tier: 0, kind: "none" };
  const forceAsk = /^[?？]/.test(text);
  const forced = text.startsWith("=");
  const body = forceAsk || forced ? text.slice(1).trim() : text;

  // A cargo question is read first: its size ("140,000 m3") is not a conversion and its
  // "how should I price it?" is not a question for the model; the server prices it on Enter.
  if (!forceAsk && !forced) {
    const cargo = parseCargoQuestion(body, context.now);
    if (cargo) return { tier: 2, kind: "cargo", question: cargo, text: body };
  }

  // A price conversion for a delivery period ("78 p/th in eur/mwh jan27"): across currencies
  // and for a future period the server converts at the forward (a look-up); a prompt period or
  // one currency converts here at once, as without a period.
  const withPeriod = splitTrailingPeriod(body);
  if (withPeriod && !context.units && context.unitsLoading && looksLikePriceConversionQuery(withPeriod.rest)) {
    return { tier: 1, kind: "convert-loading", isPrice: true };
  }
  const parts = withPeriod ? priceConversionParts(withPeriod.rest, context.units) : null;
  if (withPeriod && parts) {
    if (withPeriod.period.prompt || parts.from.currency === parts.to.currency) {
      if (parts.from.currency !== parts.to.currency && !context.fx && context.fxLoading) {
        return { tier: 1, kind: "convert-loading", isPrice: true };
      }
      const spot = convertQuery(withPeriod.rest, context.units, context.fx);
      if (spot) return { tier: 1, kind: "convert", conversion: spot };
    } else {
      return {
        tier: 2,
        kind: "lookup",
        intent: { kind: "convert", value: parts.value, from: parts.from.label, to: parts.to.label, period: withPeriod.period.code },
      };
    }
  }
  if (!context.units && context.unitsLoading && looksLikeConversionQuery(body)) {
    return { tier: 1, kind: "convert-loading", isPrice: looksLikePriceConversionQuery(body) };
  }
  const conversion = convertQuery(body, context.units, context.fx);
  if (conversion) {
    if (
      conversion.kind === "price" &&
      conversion.value === null &&
      conversion.notes[0]?.key === "answer.convert.no_fx" &&
      !context.fx &&
      context.fxLoading
    ) {
      return { tier: 1, kind: "convert-loading", isPrice: true };
    }
    return { tier: 1, kind: "convert", conversion };
  }
  if (forceAsk) {
    return body.length >= 3 ? { tier: 3, kind: "ask", question: body, forced: true } : { tier: 0, kind: "none" };
  }
  const calc = calculate(body, forced);
  if (calc) return { tier: 1, kind: "calc", calc };
  const day = gasDayAnswer(body, context.now);
  if (day) return { tier: 1, kind: "gasday", answer: day };
  if (forced) return body ? { tier: 1, kind: "not-calc", text: body } : { tier: 0, kind: "none" };

  // A spread asked for its number ("NBP TTF spread", "current NBP–TTF spread") is read live;
  // Enter still opens the study in Research → Spreads with the text.
  const live = liveSpread(body);
  if (live) return { tier: 2, kind: "lookup", intent: { kind: "spread", ...live, text: body } };

  // A spread study ("NBP vs TTF front month net of tariff") opens Research → Spreads.
  const study = spreadStudy(body);
  if (study) return { tier: 1, kind: "spreads", text: study };

  const subject = definitionSubject(body);
  if (subject) {
    const entry = findTerm(subject, context.glossary);
    if (entry) return { tier: 1, kind: "glossary", answer: glossaryAnswer(entry, context.zh) };
  }
  const intent = lookupIntent(body, { bookAllowed: context.bookAllowed, now: context.now });
  if (intent) return { tier: 2, kind: "lookup", intent };
  const bare = findTerm(body, context.glossary);
  if (bare) return { tier: 1, kind: "glossary", answer: glossaryAnswer(bare, context.zh) };
  if (subject || looksLikeQuestion(body)) return { tier: 3, kind: "ask", question: body, forced: false };
  return { tier: 0, kind: "none" };
}
