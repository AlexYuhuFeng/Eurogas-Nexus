/**
 * One ask of the whole-book what-if from the cargo panel, with every way it can end named: the
 * answer, no book to plan, a refusal (the server's own message), a failure, or no answer within
 * the wait. It never stays open: `waitMs` ends it. A pure function over an injected `ask`, so
 * the panel's hook and its tests run the same code.
 */

import type { WholeBookWhatIfBody, WholeBookWhatIfDTO } from "../../api/wholeBook.ts";

/** How long the panel waits for the whole book to be planned before it says so. */
export const WHAT_IF_WAIT_MS = 30_000;

export type WhatIfOutcome =
  | { status: "done"; found: WholeBookWhatIfDTO }
  | { status: "empty"; code: "no_book" | "not_in_scope" }
  | { status: "error"; reason: "forbidden" | "refused" | "failed"; message?: string }
  | { status: "timeout" }
  | { status: "aborted" };

export type WhatIfAsk = (
  body: WholeBookWhatIfBody,
  options: { signal: AbortSignal },
) => Promise<{ data: { what_if: WholeBookWhatIfDTO | null; empty: { code: "no_book" | "not_in_scope" } | null } }>;

function messageOf(caught: unknown): { status: number | null; message?: string } {
  const failure = caught as { status?: unknown; detail?: unknown } | null;
  const status = typeof failure?.status === "number" ? failure.status : null;
  const detail = failure?.detail;
  const message = detail && typeof detail === "object" ? (detail as { message?: unknown }).message : undefined;
  return { status, message: typeof message === "string" ? message : undefined };
}

export async function askWholeBook(
  ask: WhatIfAsk,
  body: WholeBookWhatIfBody,
  { signal, waitMs = WHAT_IF_WAIT_MS }: { signal?: AbortSignal; waitMs?: number } = {},
): Promise<WhatIfOutcome> {
  const controller = new AbortController();
  let timedOut = false;
  const onAbort = () => controller.abort();
  if (signal?.aborted) return { status: "aborted" };
  signal?.addEventListener("abort", onAbort);
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, waitMs);
  try {
    const { data } = await ask(body, { signal: controller.signal });
    if (signal?.aborted) return { status: "aborted" };
    if (data.what_if) return { status: "done", found: data.what_if };
    return { status: "empty", code: data.empty?.code ?? "no_book" };
  } catch (caught) {
    if (timedOut) return { status: "timeout" };
    if (signal?.aborted) return { status: "aborted" };
    const { status, message } = messageOf(caught);
    return {
      status: "error",
      reason: status === 401 || status === 403 ? "forbidden" : status === 422 ? "refused" : "failed",
      message,
    };
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", onAbort);
  }
}
