/**
 * Today, one step away from a sell step of the whole-book plan (WB-21): who the sale could
 * be dealt with bilaterally, as the room on each onboarded counterparty's credit line. The
 * step itself names no counterparty, and a sale over an exchange uses no credit line, so
 * this is read only when asked (`GET /api/desk/whole-book/bilateral-room`). Every figure is
 * the server's own; nothing here deals or picks a counterparty (AGENTS.md rule 8).
 */
import { useEffect, useState } from "react";

import { api } from "@/api/client";
import type { WholeBookBilateralRoomDTO } from "@/api/wholeBook";
import { moneyText, roomKey, roomLeftOut } from "@/app/model/wholeBookModel";
import { Skeleton } from "@/components/ui";
import { useApiStore } from "@/stores/api";

type Translate = (key: string, options?: Record<string, unknown>) => string;

/** Whether the person may read credit lines at all: without it the room is never offered. */
export function useMayReadRoom(): boolean {
  return useApiStore((state) => state.currentUser?.permissions.includes("risk.limits.read") ?? false);
}

export function BilateralRoom({ amount, currency, t }: { amount: number; currency: string; t: Translate }) {
  const [found, setFound] = useState<WholeBookBilateralRoomDTO | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let current = true;
    setFound(null);
    setFailed(false);
    api
      .wholeBookBilateralRoom(amount, currency)
      .then((response) => current && setFound(response.data))
      .catch(() => current && setFailed(true));
    return () => {
      current = false;
    };
  }, [amount, currency]);

  if (failed) return <p className="recon-note muted">{t("wholebook.room.failed")}</p>;
  if (!found) return <Skeleton label={t("wholebook.room.loading")} rows={2} />;
  const left = roomLeftOut(found);
  return (
    <div data-whole-book="bilateral-room">
      <p className="recon-note muted">{t("wholebook.room.head", { amount: moneyText(found.amount, found.currency) })}</p>
      {found.counterparties.length === 0 ? (
        <p className="recon-text">{t("wholebook.room.none")}</p>
      ) : (
        <ul className="recon-breaks">
          {found.counterparties.map((row) => (
            <li key={row.counterparty_id} className="recon-text" data-fits={row.fits === null ? "unknown" : String(row.fits)}>
              {row.counterparty}
              <span className="recon-meta muted">
                {" "}
                {t(roomKey(row), {
                  room: moneyText(Math.max(row.room, 0), row.currency),
                  after: moneyText(row.room_after ?? 0, row.currency),
                  short: moneyText(row.room_after ?? 0, row.currency),
                  currency: row.currency,
                })}
                {row.unvalued_legs > 0 && ` · ${t("wholebook.room.unvalued")}`}
              </span>
            </li>
          ))}
        </ul>
      )}
      {!found.access_listed && <p className="recon-note muted">{t("wholebook.room.not_listed")}</p>}
      {left > 0 && <p className="recon-note muted">{t("wholebook.room.left_out", { count: left })}</p>}
    </div>
  );
}
