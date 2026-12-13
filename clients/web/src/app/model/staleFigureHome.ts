/**
 * Where a figure of the desk read (`GET /api/desk/today`, its `stale_figures`) is shown: every
 * figure has one home page, and the freshness list leads there (FRESH-02). The keys are the
 * server's (`application/desk_today.py`): `price.<hub>`, `spread.<hub>.<ref>`,
 * `position.net.*`, `mark.<hub>`, `pnl.day_change.<hub>`, `limit.credit.*`, `limit.mandate.*`,
 * `outages.active`, `storage.nwe.fill`, `balance.nwe.supply_call`.
 */

export interface FigureHome {
  readonly page: "market" | "contracts" | "research";
  readonly task: string;
  /** Query parameters the page reads to open on the figure's view. */
  readonly params?: Readonly<Record<string, string>>;
}

/** The page that shows a figure; an unknown key opens Board, where the desk's hubs are. */
export function staleFigureHome(key: string): FigureHome {
  const head = key.split(".")[0];
  switch (head) {
    case "position":
    case "mark":
    case "pnl":
      // Book → Position: the net position, the marks and the day's P&L by hub.
      return { page: "contracts", task: "overview" };
    case "limit":
      // Book → Limits: every credit and mandate limit with its use.
      return { page: "contracts", task: "exposure" };
    case "outages":
      // Opportunities → Map: outages in the panel beside the map.
      return { page: "market", task: "network" };
    case "storage":
      return { page: "research", task: "fundamentals", params: { view: "storage" } };
    case "balance":
      return { page: "research", task: "fundamentals", params: { view: "balance" } };
    default:
      // Prices and spreads: Opportunities → Board.
      return { page: "market", task: "board" };
  }
}
