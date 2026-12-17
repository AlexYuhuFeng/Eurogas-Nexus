/** Types and helpers the operations screen's parts share: the translate function, the desk's day and where a line sends the trader. */

import { localDay } from "@/app/model/operationsModel";
import i18n from "i18next";


export type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Where a line of the screen sends the trader (the shell does the move). */
export type OpsTarget =
  | { kind: "contracts" }
  | { kind: "storage" }
  | { kind: "book" }
  | { kind: "opportunities" }
  /** Nominations (an assessment, never a submission) for the line's contract and quantity. */
  | { kind: "nominations"; contract: string; quantityMwh: number | null; gasDay: string };

/** A gas day in the reader's language (review round 3, R12): "Thu 3 Dec", "12月3日 周四". */
export function deskDay(day: string | null | undefined, weekday = false): string {
  return localDay(String(day ?? ""), weekday, i18n.language);
}
