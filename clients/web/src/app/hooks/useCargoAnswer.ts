/**
 * The answer bar's cargo panel: the question as read, edited field by field, priced by the
 * server (`POST /api/lng/cargo-hypothetical`) on Enter or after an edit. A missing minimum
 * (term, size, arrival) is asked for in the panel and nothing is sent until it is given.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api, type CargoHypotheticalDTO } from "@/api/client";
import type { WholeBookWhatIfDTO } from "@/api/wholeBook";
import { missingFields, type CargoField, type CargoQuestion } from "@/app/answer/cargoQuestion";
import { requestFromQuestion, whatIfAction } from "@/app/model/cargoHypothetical";

export type CargoState =
  | { status: "idle" }
  | { status: "editing"; text: string; question: CargoQuestion; missing: CargoField[] }
  | { status: "running"; text: string; question: CargoQuestion }
  | { status: "done"; text: string; question: CargoQuestion; result: CargoHypotheticalDTO; chosen: string | null }
  | { status: "error"; text: string; question: CargoQuestion; reason: "forbidden" | "refused" | "failed"; message?: string };

/** The whole-book what-if of one ranked terminal's cargo, shown in the panel in place of the answer until Back. */
export type CargoWhatIfState =
  | { status: "idle" }
  | { status: "running"; terminalId: string }
  | { status: "done"; terminalId: string; found: WholeBookWhatIfDTO; nowMs: number }
  | { status: "empty"; terminalId: string; code: "no_book" | "not_in_scope" }
  | { status: "error"; terminalId: string; reason: "forbidden" | "refused" | "failed"; message?: string };

export interface CargoController {
  state: CargoState;
  whatIf: CargoWhatIfState;
  /** Ask the whole book what this row's cargo does (the server's own `add_cargo` change, forwarded as it is). */
  openWhatIf: (terminalId: string) => void;
  /** Back to the cargo answer. */
  closeWhatIf: () => void;
  /** The caller's permissions: the whole-book what-if needs `portfolio.read` (the server re-checks, and the caller must see every book). */
  permissions: readonly string[];
  /** Whether this caller may price a cargo (the server re-checks). */
  allowed: boolean;
  start: (text: string, question: CargoQuestion) => void;
  update: (patch: Partial<CargoQuestion>) => void;
  choose: (terminalId: string) => void;
  retry: () => void;
  close: () => void;
}

export function useCargoAnswer({ open, permissions }: { open: boolean; permissions: readonly string[] }): CargoController {
  const [state, setState] = useState<CargoState>({ status: "idle" });
  const [whatIf, setWhatIf] = useState<CargoWhatIfState>({ status: "idle" });
  const abort = useRef<AbortController | null>(null);
  const whatIfAbort = useRef<AbortController | null>(null);
  const allowed = permissions.includes("market.read");

  const closeWhatIf = useCallback(() => {
    whatIfAbort.current?.abort();
    whatIfAbort.current = null;
    setWhatIf({ status: "idle" });
  }, []);

  const price = useCallback((text: string, question: CargoQuestion) => {
    abort.current?.abort();
    closeWhatIf();
    const missing = missingFields(question);
    const body = requestFromQuestion(question);
    if (missing.length || !body) {
      setState({ status: "editing", text, question, missing });
      return;
    }
    if (!allowed) {
      setState({ status: "error", text, question, reason: "forbidden" });
      return;
    }
    const controller = new AbortController();
    abort.current = controller;
    setState({ status: "running", text, question });
    api
      .cargoHypothetical(body, { signal: controller.signal })
      .then((response) => {
        if (!controller.signal.aborted) setState({ status: "done", text, question, result: response.data, chosen: null });
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        const status = caught instanceof ApiError ? caught.status : null;
        const detail = caught instanceof ApiError && caught.detail && typeof caught.detail === "object"
          ? (caught.detail as { message?: string }) : null;
        setState({
          status: "error",
          text,
          question,
          reason: status === 401 || status === 403 ? "forbidden" : status === 422 ? "refused" : "failed",
          message: detail?.message,
        });
      });
  }, [allowed, closeWhatIf]);

  const close = useCallback(() => {
    abort.current?.abort();
    abort.current = null;
    closeWhatIf();
    setState({ status: "idle" });
  }, [closeWhatIf]);

  useEffect(() => {
    if (!open) close();
  }, [open, close]);

  const openWhatIf = (terminalId: string) => {
    if (state.status !== "done") return;
    const row = state.result.rows.find((item) => item.terminal_id === terminalId) ?? null;
    const action = whatIfAction(row, permissions);
    if (!action || action.state !== "ready") return;
    whatIfAbort.current?.abort();
    const controller = new AbortController();
    whatIfAbort.current = controller;
    setWhatIf({ status: "running", terminalId });
    api
      .wholeBookWhatIf(action.body, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted) return;
        const { what_if: found, empty } = response.data;
        if (found) setWhatIf({ status: "done", terminalId, found, nowMs: Date.now() });
        else setWhatIf({ status: "empty", terminalId, code: empty?.code ?? "no_book" });
      })
      .catch((caught: unknown) => {
        if (controller.signal.aborted) return;
        const status = caught instanceof ApiError ? caught.status : null;
        const detail = caught instanceof ApiError && caught.detail && typeof caught.detail === "object"
          ? (caught.detail as { message?: string }) : null;
        setWhatIf({
          status: "error",
          terminalId,
          reason: status === 401 || status === 403 ? "forbidden" : status === 422 ? "refused" : "failed",
          message: detail?.message,
        });
      });
  };

  const current = state.status === "idle" ? null : state;
  return {
    state,
    permissions,
    whatIf,
    openWhatIf,
    closeWhatIf,
    allowed,
    start: price,
    update: (patch) => { if (current) price(current.text, { ...current.question, ...patch }); },
    choose: (terminalId) => setState((now) => (now.status === "done" ? { ...now, chosen: terminalId } : now)),
    retry: () => { if (current) price(current.text, current.question); },
    close,
  };
}
