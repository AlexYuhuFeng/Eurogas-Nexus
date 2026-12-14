/**
 * The answer bar's cargo panel: the question as read, edited field by field, priced by the
 * server (`POST /api/lng/cargo-hypothetical`) on Enter or after an edit. A missing minimum
 * (term, size, arrival) is asked for in the panel and nothing is sent until it is given.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api, type CargoHypotheticalDTO } from "@/api/client";
import { missingFields, type CargoField, type CargoQuestion } from "@/app/answer/cargoQuestion";
import { requestFromQuestion } from "@/app/model/cargoHypothetical";

export type CargoState =
  | { status: "idle" }
  | { status: "editing"; text: string; question: CargoQuestion; missing: CargoField[] }
  | { status: "running"; text: string; question: CargoQuestion }
  | { status: "done"; text: string; question: CargoQuestion; result: CargoHypotheticalDTO; chosen: string | null }
  | { status: "error"; text: string; question: CargoQuestion; reason: "forbidden" | "refused" | "failed"; message?: string };

export interface CargoController {
  state: CargoState;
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
  const abort = useRef<AbortController | null>(null);
  const allowed = permissions.includes("market.read");

  const price = useCallback((text: string, question: CargoQuestion) => {
    abort.current?.abort();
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
  }, [allowed]);

  const close = useCallback(() => {
    abort.current?.abort();
    abort.current = null;
    setState({ status: "idle" });
  }, []);

  useEffect(() => {
    if (!open) close();
  }, [open, close]);

  const current = state.status === "idle" ? null : state;
  return {
    state,
    allowed,
    start: price,
    update: (patch) => { if (current) price(current.text, { ...current.question, ...patch }); },
    choose: (terminalId) => setState((now) => (now.status === "done" ? { ...now, chosen: terminalId } : now)),
    retry: () => { if (current) price(current.text, current.question); },
    close,
  };
}
